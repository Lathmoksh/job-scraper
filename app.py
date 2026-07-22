import os
import json
import urllib.parse
from typing import Optional, List, Dict, Any
from fastapi import FastAPI, Request, Query, HTTPException, BackgroundTasks
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, HttpUrl

from adapters.base import JobListing
from adapters.fast_path import scrape_fast_path
from adapters.playwright_fallback import scrape_playwright_fallback
from tracker import JobTracker
from utils import extract_company_name_from_url, normalize_text

# ─── App Initialization ────────────────────────────────────────────────────────

app = FastAPI(
    title="Universal Job Scraper API",
    description="Automated multi-tier job scraper pipeline",
    version="2.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

INDIA_CITY_KEYWORDS = [
    "india", "bangalore", "bengaluru", "mumbai", "hyderabad",
    "pune", "chennai", "delhi", "gurgaon", "gurugram", "ncr",
    "noida", "kochi", "kolkata", "ahmedabad", "remote india",
    "anywhere india", "pan india", "in-"
]

class ScrapeRequest(BaseModel):
    url: str
    location: Optional[str] = "india"
    title: Optional[str] = None
    department: Optional[str] = None
    remote: Optional[bool] = False
    force_playwright: Optional[bool] = False

# ─── Core Pipeline Function ────────────────────────────────────────────────────

def run_pipeline(
    raw_url: str,
    location_filter: Optional[str] = "india",
    title_filter: Optional[str] = None,
    department_filter: Optional[str] = None,
    remote_only: bool = False,
    force_playwright: bool = False,
    db_path: str = "jobs_tracker.db"
) -> Dict[str, Any]:
    
    url = raw_url.strip()
    if not url.startswith("http://") and not url.startswith("https://"):
        url = "https://" + url

    parsed = urllib.parse.urlparse(url)
    company_name = extract_company_name_from_url(url)
    
    query_params = urllib.parse.parse_qs(parsed.query)
    url_loc = query_params.get("l", query_params.get("location", [""]))[0]
    effective_location = location_filter or url_loc or "india"

    jobs: List[JobListing] = []
    method = ""

    # Tier 1: Fast Path REST API
    if not force_playwright:
        try:
            jobs = scrape_fast_path(url, location_filter=effective_location)
            if jobs:
                method = "fast-path"
        except Exception:
            pass

    # Tier 2 & 3: Browser Interception + Universal DOM Fallback
    if not jobs:
        # Tier 2: Live API Interception
        try:
            from api_client import JobApiClient
            client = JobApiClient()
            client._location_filter = effective_location
            jobs, _ = client._live_intercept(url, location_filter=effective_location)
            if jobs:
                method = "api-intercept"
        except Exception:
            pass

        # Tier 3: Universal DOM Fallback
        if not jobs or len(jobs) < 2:
            try:
                dom_jobs = scrape_playwright_fallback(url)
                if dom_jobs and len(dom_jobs) > len(jobs):
                    jobs = dom_jobs
                    method = "dom-heuristic"
            except Exception:
                pass

    if not jobs:
        return {
            "success": False,
            "company": company_name,
            "url": url,
            "count": 0,
            "jobs": [],
            "message": "No jobs found. The site may require authentication or bot verification."
        }

    # Store in SQLite database
    company_name = jobs[0].company or company_name
    tracker = JobTracker(db_path)
    tracker.process_listings(jobs, company_name)
    active_jobs = tracker.get_active_listings(company_name)

    # Filter listings
    filtered = active_jobs
    if effective_location and effective_location.lower() != "all":
        q = normalize_text(effective_location)
        is_india = "india" in q
        matched = []
        for j in filtered:
            loc = normalize_text(j.location or "")
            t_str = normalize_text(j.title or "")
            if is_india:
                if loc == "in" or any(kw in loc or kw in t_str for kw in INDIA_CITY_KEYWORDS):
                    matched.append(j)
            else:
                if q in loc:
                    matched.append(j)
        filtered = matched

    if title_filter:
        q = normalize_text(title_filter)
        filtered = [j for j in filtered if q in normalize_text(j.title or "")]

    if department_filter:
        q = normalize_text(department_filter)
        filtered = [j for j in filtered if q in normalize_text(j.department or "")]

    if remote_only:
        filtered = [
            j for j in filtered
            if j.remote
            or "remote" in normalize_text(j.location or "")
            or "remote" in normalize_text(j.title or "")
        ]

    job_dicts = [j.to_dict() for j in filtered]

    return {
        "success": True,
        "company": company_name,
        "url": url,
        "location_filter": effective_location,
        "total_extracted": len(jobs),
        "total_active": len(active_jobs),
        "count": len(job_dicts),
        "method": method,
        "jobs": job_dicts
    }

# ─── API Routes ────────────────────────────────────────────────────────────────

@app.post("/api/scrape")
def api_scrape_post(req: ScrapeRequest):
    res = run_pipeline(
        raw_url=req.url,
        location_filter=req.location,
        title_filter=req.title,
        department_filter=req.department,
        remote_only=req.remote or False,
        force_playwright=req.force_playwright or False
    )
    return JSONResponse(content=res)

@app.get("/api/scrape")
def api_scrape_get(
    url: str = Query(..., description="Target Career Page URL"),
    location: Optional[str] = Query("india", description="Location filter"),
    title: Optional[str] = Query(None, description="Title keyword filter"),
    force_playwright: bool = Query(False, description="Force headless browser")
):
    res = run_pipeline(
        raw_url=url,
        location_filter=location,
        title_filter=title,
        force_playwright=force_playwright
    )
    return JSONResponse(content=res)

# ─── Web Interface (Frontend HTML) ─────────────────────────────────────────────

HTML_UI = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Universal Job Scraper Portal</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
    <style>
        :root {
            --bg-dark: #0b0f19;
            --card-bg: rgba(17, 24, 39, 0.7);
            --border-color: rgba(255, 255, 255, 0.1);
            --primary-gradient: linear-gradient(135deg, #6366f1 0%, #8b5cf6 50%, #d946ef 100%);
            --text-main: #f3f4f6;
            --text-muted: #9ca3af;
            --accent-green: #10b981;
            --accent-blue: #3b82f6;
        }

        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
        }

        body {
            background-color: var(--bg-dark);
            background-image: 
                radial-gradient(at 0% 0%, rgba(99, 102, 241, 0.15) 0px, transparent 50%),
                radial-gradient(at 100% 100%, rgba(217, 70, 239, 0.15) 0px, transparent 50%);
            color: var(--text-main);
            min-height: 100vh;
            display: flex;
            flex-direction: column;
            align-items: center;
            padding: 2rem 1rem;
        }

        .container {
            width: 100%;
            max-width: 1000px;
        }

        header {
            text-align: center;
            margin-bottom: 2.5rem;
        }

        .badge {
            display: inline-block;
            padding: 0.25rem 0.75rem;
            background: rgba(99, 102, 241, 0.1);
            border: 1px solid rgba(99, 102, 241, 0.3);
            border-radius: 9999px;
            color: #818cf8;
            font-size: 0.85rem;
            font-weight: 500;
            margin-bottom: 1rem;
        }

        h1 {
            font-size: 2.5rem;
            font-weight: 700;
            letter-spacing: -0.02em;
            background: var(--primary-gradient);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            margin-bottom: 0.5rem;
        }

        p.subtitle {
            color: var(--text-muted);
            font-size: 1.05rem;
        }

        .search-card {
            background: var(--card-bg);
            backdrop-filter: blur(16px);
            border: 1px solid var(--border-color);
            border-radius: 1.25rem;
            padding: 2rem;
            box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.5);
            margin-bottom: 2rem;
        }

        .form-grid {
            display: grid;
            grid-template-columns: 1fr;
            gap: 1.25rem;
        }

        @media (min-width: 640px) {
            .form-grid-row {
                display: grid;
                grid-template-columns: 2fr 1fr;
                gap: 1rem;
            }
        }

        .input-group {
            display: flex;
            flex-direction: column;
            gap: 0.5rem;
        }

        label {
            font-size: 0.875rem;
            font-weight: 500;
            color: var(--text-muted);
        }

        input[type="text"] {
            width: 100%;
            padding: 0.85rem 1rem;
            background: rgba(15, 23, 42, 0.6);
            border: 1px solid var(--border-color);
            border-radius: 0.75rem;
            color: #fff;
            font-size: 1rem;
            outline: none;
            transition: border-color 0.2s, box-shadow 0.2s;
        }

        input[type="text"]:focus {
            border-color: #6366f1;
            box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.2);
        }

        .btn-submit {
            width: 100%;
            margin-top: 1rem;
            padding: 0.9rem 1.5rem;
            background: var(--primary-gradient);
            border: none;
            border-radius: 0.75rem;
            color: white;
            font-size: 1rem;
            font-weight: 600;
            cursor: pointer;
            transition: transform 0.15s, opacity 0.2s, box-shadow 0.2s;
            display: flex;
            justify-content: center;
            align-items: center;
            gap: 0.5rem;
            box-shadow: 0 10px 20px -5px rgba(99, 102, 241, 0.4);
        }

        .btn-submit:hover {
            opacity: 0.95;
            transform: translateY(-1px);
        }

        .btn-submit:active {
            transform: translateY(0);
        }

        .btn-submit:disabled {
            opacity: 0.6;
            cursor: not-allowed;
        }

        .status-box {
            display: none;
            padding: 1rem;
            background: rgba(59, 130, 246, 0.1);
            border: 1px solid rgba(59, 130, 246, 0.3);
            border-radius: 0.75rem;
            color: #60a5fa;
            font-size: 0.95rem;
            margin-top: 1rem;
            text-align: center;
        }

        .spinner {
            width: 1.25rem;
            height: 1.25rem;
            border: 2px solid rgba(255,255,255,0.3);
            border-radius: 50%;
            border-top-color: white;
            animation: spin 0.8s linear infinite;
            display: inline-block;
        }

        @keyframes spin {
            to { transform: rotate(360deg); }
        }

        .results-section {
            display: none;
        }

        .results-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 1rem;
        }

        .action-btns {
            display: flex;
            gap: 0.5rem;
        }

        .btn-secondary {
            padding: 0.5rem 1rem;
            background: rgba(255, 255, 255, 0.08);
            border: 1px solid var(--border-color);
            border-radius: 0.5rem;
            color: var(--text-main);
            font-size: 0.85rem;
            font-weight: 500;
            cursor: pointer;
            transition: background 0.2s;
        }

        .btn-secondary:hover {
            background: rgba(255, 255, 255, 0.15);
        }

        .jobs-grid {
            display: grid;
            grid-template-columns: 1fr;
            gap: 1rem;
            margin-bottom: 2rem;
        }

        .job-card {
            background: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 0.75rem;
            padding: 1.25rem;
            display: flex;
            flex-direction: column;
            gap: 0.5rem;
            transition: border-color 0.2s, transform 0.2s;
        }

        .job-card:hover {
            border-color: rgba(99, 102, 241, 0.5);
            transform: translateY(-2px);
        }

        .job-title {
            font-size: 1.1rem;
            font-weight: 600;
            color: #fff;
        }

        .job-meta {
            display: flex;
            flex-wrap: wrap;
            gap: 0.75rem;
            font-size: 0.85rem;
            color: var(--text-muted);
        }

        .job-meta span {
            display: flex;
            align-items: center;
            gap: 0.25rem;
        }

        .job-link {
            align-self: flex-start;
            margin-top: 0.5rem;
            color: #818cf8;
            font-size: 0.875rem;
            font-weight: 500;
            text-decoration: none;
        }

        .job-link:hover {
            text-decoration: underline;
        }

        .json-box {
            background: #0f172a;
            border: 1px solid var(--border-color);
            border-radius: 0.75rem;
            padding: 1rem;
            font-family: 'JetBrains Mono', monospace;
            font-size: 0.85rem;
            color: #38bdf8;
            max-height: 400px;
            overflow-y: auto;
            white-space: pre-wrap;
            word-break: break-all;
        }

        .tab-bar {
            display: flex;
            gap: 1rem;
            border-bottom: 1px solid var(--border-color);
            margin-bottom: 1rem;
        }

        .tab {
            padding: 0.5rem 0.25rem;
            color: var(--text-muted);
            font-size: 0.95rem;
            font-weight: 500;
            cursor: pointer;
            border-bottom: 2px solid transparent;
        }

        .tab.active {
            color: #fff;
            border-bottom-color: #6366f1;
        }
    </style>
</head>
<body>

    <div class="container">
        <header>
            <span class="badge">Universal Production Engine</span>
            <h1>Job Extraction Portal</h1>
            <p class="subtitle">Enter any company career page URL to extract structured job listings.</p>
        </header>

        <div class="search-card">
            <form id="scrapeForm" onsubmit="handleScrape(event)">
                <div class="form-grid">
                    <div class="input-group">
                        <label for="url">Company Career URL</label>
                        <input type="text" id="url" placeholder="e.g. https://jobs.apple.com/en-in/search?location=india-INDC" required>
                    </div>
                    <div class="form-grid-row">
                        <div class="input-group">
                            <label for="location">Location Filter</label>
                            <input type="text" id="location" value="india" placeholder="e.g. india, bangalore, all">
                        </div>
                        <div class="input-group">
                            <label for="title">Title Keyword (Optional)</label>
                            <input type="text" id="title" placeholder="e.g. engineer">
                        </div>
                    </div>
                    <button type="submit" id="submitBtn" class="btn-submit">
                        <span>Extract Jobs</span>
                    </button>
                </div>
            </form>

            <div id="statusBox" class="status-box">
                <span class="spinner"></span>
                <span id="statusText">Running multi-tier extraction pipeline...</span>
            </div>
        </div>

        <div id="resultsSection" class="results-section">
            <div class="results-header">
                <div>
                    <h2 id="companyHeading">Extraction Results</h2>
                    <p id="statsSummary" style="color: var(--text-muted); font-size: 0.9rem;"></p>
                </div>
                <div class="action-btns">
                    <button class="btn-secondary" onclick="copyJSON()">Copy JSON</button>
                    <button class="btn-secondary" onclick="downloadJSON()">Download JSON</button>
                </div>
            </div>

            <div class="tab-bar">
                <div id="tabCards" class="tab active" onclick="switchTab('cards')">Job Cards</div>
                <div id="tabJson" class="tab" onclick="switchTab('json')">Raw JSON</div>
            </div>

            <div id="cardsView" class="jobs-grid"></div>
            <div id="jsonView" class="json-box" style="display: none;"></div>
        </div>
    </div>

    <script>
        let currentResult = null;

        async function handleScrape(e) {
            e.preventDefault();
            const url = document.getElementById('url').value;
            const location = document.getElementById('location').value;
            const title = document.getElementById('title').value;
            const submitBtn = document.getElementById('submitBtn');
            const statusBox = document.getElementById('statusBox');
            const resultsSection = document.getElementById('resultsSection');

            submitBtn.disabled = true;
            statusBox.style.display = 'block';
            resultsSection.style.display = 'none';

            try {
                const response = await fetch('/api/scrape', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        url: url,
                        location: location || 'india',
                        title: title || null
                    })
                });

                const data = await response.json();
                currentResult = data;

                if (data.success && data.jobs.length > 0) {
                    renderResults(data);
                } else {
                    alert(data.message || 'No jobs found for the specified filters.');
                }
            } catch (err) {
                alert('Scraping error: ' + err.message);
            } finally {
                submitBtn.disabled = false;
                statusBox.style.display = 'none';
            }
        }

        function renderResults(data) {
            const resultsSection = document.getElementById('resultsSection');
            const companyHeading = document.getElementById('companyHeading');
            const statsSummary = document.getElementById('statsSummary');
            const cardsView = document.getElementById('cardsView');
            const jsonView = document.getElementById('jsonView');

            companyHeading.innerText = `${data.company} (${data.count} Jobs Found)`;
            statsSummary.innerText = `Method: ${data.method} | Total Extracted: ${data.total_extracted}`;

            cardsView.innerHTML = data.jobs.map(j => `
                <div class="job-card">
                    <div class="job-title">${j.title}</div>
                    <div class="job-meta">
                        <span>🏢 ${j.company}</span>
                        <span>📍 ${j.location || 'N/A'}</span>
                        ${j.department ? `<span>📁 ${j.department}</span>` : ''}
                    </div>
                    <a class="job-link" href="${j.apply_url}" target="_blank">Apply Now &rarr;</a>
                </div>
            `).join('');

            jsonView.innerText = JSON.stringify(data.jobs, null, 2);
            resultsSection.style.display = 'block';
        }

        function switchTab(type) {
            document.getElementById('tabCards').classList.toggle('active', type === 'cards');
            document.getElementById('tabJson').classList.toggle('active', type === 'json');
            document.getElementById('cardsView').style.display = type === 'cards' ? 'grid' : 'none';
            document.getElementById('jsonView').style.display = type === 'json' ? 'block' : 'none';
        }

        function copyJSON() {
            if (!currentResult) return;
            navigator.clipboard.writeText(JSON.stringify(currentResult.jobs, null, 2));
            alert('JSON copied to clipboard!');
        }

        function downloadJSON() {
            if (!currentResult) return;
            const blob = new Blob([JSON.stringify(currentResult.jobs, null, 2)], { type: 'application/json' });
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = `${currentResult.company.toLowerCase()}_jobs.json`;
            a.click();
        }
    </script>
</body>
</html>
"""

@app.get("/", response_class=HTMLResponse)
def index():
    return HTML_UI
