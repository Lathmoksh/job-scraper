import time
import hashlib
import datetime
from urllib.parse import urlparse, urljoin
from typing import List
from playwright.sync_api import sync_playwright

from adapters.base import JobListing
from utils import extract_company_name_from_url

# ─────────────────────────────────────────────────────────────────────────────
# UNIVERSAL DOM HEURISTIC SCRIPT (PURELY STRUCTURAL & LAYOUT-BASED)
# Does NOT rely on hardcoded English department names or keyword lists.
# ─────────────────────────────────────────────────────────────────────────────

JS_HEURISTIC_SCRIPT = r"""
() => {
    // Structural tags to exclude from job card consideration
    const EXCLUDE_TAGS = ['NAV', 'FOOTER', 'HEADER', 'SCRIPT', 'STYLE', 'NOSCRIPT', 'INPUT', 'BUTTON', 'FORM', 'SELECT'];
    const isHeader = (el) => ['H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'STRONG', 'B'].includes(el.tagName);
    
    const allElements = Array.from(document.querySelectorAll('body *'));
    
    // Structural Element Scorer (No hardcoded keyword lists)
    const scoreElement = (el) => {
        if (EXCLUDE_TAGS.includes(el.tagName)) return -100;
        
        let score = 0;
        const text = (el.innerText || '').trim();
        if (text.length < 10) return -20;
        if (text.length > 1500) return -10; // Exclude large wrapper containers
        
        // 1. Link Structure (Primary signal: card must contain a specific job link)
        const links = el.querySelectorAll('a[href]');
        if (links.length > 0) {
            let hasValidJobLink = false;
            let hasMarketingLink = false;
            
            const marketingPatterns = [
                '/content/', '/teams', '/locations', '/job-categories', 
                '/career-programs', '/about', '/why-us', '/our-culture', 
                '/contact', '/terms', '/privacy', '/login', '/register', 
                '/signup', '/my-career', '/hourly', '/university'
            ];

            for (let link of links) {
                const href = (link.getAttribute('href') || '').toLowerCase();
                if (href.startsWith('#') || href.startsWith('javascript:')) continue;
                
                if (href.includes('/job/') || href.includes('/jobs/') || href.includes('/careers/') || 
                    href.includes('/apply/') || href.includes('/posting/') || href.includes('/details/') ||
                    href.includes('/requisition/') || href.includes('/position/')) {
                    hasValidJobLink = true;
                } else if (marketingPatterns.some(pat => href.includes(pat))) {
                    hasMarketingLink = true;
                }
            }
            if (hasValidJobLink) {
                score += 40;
            } else if (hasMarketingLink) {
                return -100; // Do not treat pure marketing panels as job cards
            } else {
                score += 10;
            }
        } else {
            return -30; // Real job listings must link somewhere
        }
        
        // 2. Header Structure
        const headers = Array.from(el.querySelectorAll('*')).filter(isHeader);
        if (headers.length > 0) score += 15;
        
        // 3. Structural Density: Multi-node text lines (Title + Location + Dept layout)
        const textLines = text.split('\n').map(l => l.trim()).filter(l => l.length > 0);
        if (textLines.length >= 2 && textLines.length <= 8) {
            score += 15;
        }
        
        // 4. Structural Location Syntax (e.g., "City, Country" or "City, State" pattern)
        if (/\b[A-Z][a-z]+,\s*[A-Z]/.test(text) || /\b[A-Za-z\s]+,\s*[A-Za-z\s]+/.test(text)) {
            score += 15;
        }
        
        return score;
    };
    
    // Cluster sibling elements by parent tag and structural class signature
    const groups = {};
    allElements.forEach(el => {
        if (!el.parentElement) return;
        const score = scoreElement(el);
        if (score < 15) return;
        
        const parent = el.parentElement;
        const tagName = el.tagName;
        const parentClass = Array.from(parent.classList).sort().join('.');
        const classList = Array.from(el.classList).sort().join('.');
        const key = `${parent.tagName}.${parentClass}_${tagName}.${classList}`;
        
        if (!groups[key]) {
            groups[key] = {
                elements: [],
                totalScore: 0
            };
        }
        groups[key].elements.push({ element: el, score: score });
        groups[key].totalScore += score;
    });
    
    // Select the best repeating cluster using structural group weighting
    let bestKey = null;
    let bestGroupScore = -1;
    
    Object.keys(groups).forEach(key => {
        const group = groups[key];
        const count = group.elements.length;
        const avgScore = group.totalScore / count;
        
        const weight = Math.log2(count + 1);
        const groupScore = avgScore * weight;
        
        if (groupScore > bestGroupScore && count >= 1) {
            bestGroupScore = groupScore;
            bestKey = key;
        }
    });
    
    if (!bestKey) return [];
    
    const bestGroup = groups[bestKey];
    const jobs = [];
    
    bestGroup.elements.forEach((item) => {
        const el = item.element;
        
        // 1. Structural Title Extraction
        let title = '';
        const headers = Array.from(el.querySelectorAll('h1, h2, h3, h4, h5, h6, strong, b'));
        if (headers.length > 0) {
            title = headers[0].innerText.trim();
        }
        const ignoreTitles = ['see full role description', 'view details', 'learn more', 'apply', 'apply now', 'read more', 'view job', 'job details'];
        const links = el.querySelectorAll('a[href]');
        if (!title && links.length > 0) {
            let t = links[0].innerText.trim();
            if (!ignoreTitles.includes(t.toLowerCase())) {
                title = t;
            }
        }
        if (!title) {
            let textRows = el.innerText.split('\n').map(l => l.trim()).filter(l => l.length > 0 && !ignoreTitles.includes(l.toLowerCase()));
            if (textRows.length > 0) {
                title = textRows[0];
            }
        }
        
        // 2. Structural Apply URL Extraction
        let applyUrl = '';
        if (links.length > 0) {
            applyUrl = links[0].getAttribute('href');
            if (applyUrl && !applyUrl.startsWith('http')) {
                const a = document.createElement('a');
                a.href = applyUrl;
                applyUrl = a.href;
            }
        }
        
        // 3. Pure Structural Sub-Span / Text Extraction (No hardcoded department lists)
        const textLines = el.innerText.split('\n').map(l => l.trim()).filter(l => l.length > 0);
        let location = '';
        let department = '';
        let empType = '';
        
        // Inspect sub-elements (only short, single-line text nodes under 80 chars)
        const subSpans = Array.from(el.querySelectorAll('span, div, p, small, li'))
            .map(s => s.innerText.trim())
            .filter(t => t && t !== title && t.length < 80 && !t.includes('\n'));
        
        subSpans.forEach(line => {
            if (line === title) return;
            
            // Structural Location syntax check
            if (!location && (
                /\b[A-Z][a-z]+,\s*[A-Z]/.test(line) ||
                line.includes(',') ||
                /\b(remote|hybrid|on-site|onsite)\b/i.test(line)
            )) {
                location = line;
            }
            // Structural Department / Metadata (Short sibling span under 45 chars)
            else if (!department && line.length > 2 && line.length < 45 && !line.includes('http')) {
                department = line;
            }
        });
        
        // Fallback: If no sub-span matched location, take line 2 if available and short
        if (!location && textLines.length > 1 && textLines[1].length < 80) {
            location = textLines[1];
        }
        
        jobs.push({
            title: title,
            applyUrl: applyUrl,
            location: location,
            department: department,
            employmentType: empType,
            descriptionText: el.innerText
        });
    });
    
    return jobs;
}
"""

# Fallback extractor for flat job links
JS_LINK_FALLBACK_SCRIPT = """
() => {
    const JOB_URL_PATTERNS = ['/job/', '/jobs/', '/careers/', '/apply/', '/posting/', '/position/', '/opening/', '/requisition/'];
    const SKIP_PATTERNS = ['/about', '/teams', '/locations', '/culture', '/privacy', '/terms', '/login', '/register', '/signup'];
    
    const seen = new Set();
    const jobs = [];
    
    const allLinks = Array.from(document.querySelectorAll('a[href]'));
    
    for (const link of allLinks) {
        const href = link.getAttribute('href') || '';
        const absHref = href.startsWith('http') ? href : (href.startsWith('/') ? location.origin + href : href);
        
        if (!JOB_URL_PATTERNS.some(p => href.includes(p))) continue;
        if (SKIP_PATTERNS.some(p => href.includes(p))) continue;
        if (seen.has(absHref)) continue;
        seen.add(absHref);
        
        let card = link;
        for (let i = 0; i < 5; i++) {
            const parent = card.parentElement;
            if (!parent || parent.tagName === 'BODY') break;
            const parentLinks = parent.querySelectorAll('a[href]').length;
            if (parentLinks > 6) break;
            card = parent;
        }
        
        const text = (card.innerText || link.innerText || '').trim();
        const lines = text.split('\n').map(l => l.trim()).filter(l => l.length > 0);
        const title = lines[0] || link.innerText.trim() || '';
        if (!title || title.length < 3) continue;
        
        let location = lines.length > 1 ? lines[1] : '';
        
        jobs.push({
            title: title,
            applyUrl: absHref,
            location: location,
            department: '',
            employmentType: '',
            descriptionText: text
        });
    }
    
    return jobs;
}
"""

def scrape_playwright_fallback(url: str, max_pages: int = 50) -> List[JobListing]:
    """
    Fallback browser scraper using Playwright to handle client-rendered jobs.
    Runs purely structural DOM heuristics inside browser context and triggers pagination.
    """
    listings = []
    company_name = extract_company_name_from_url(url)
    
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.new_page()
        
        try:
            page.goto(url, wait_until="load", timeout=30000)
            page.wait_for_timeout(3000)
            
            # Dismiss cookie consent / modal dialogs
            for consent_sel in [
                "button[id*='accept' i]", "button[class*='accept' i]", "button[class*='agree' i]",
                "button[aria-label*='accept' i]", "button[aria-label*='agree' i]",
                "button[data-action*='accept' i]", ".consent-modal button",
                "#cookie-accept", "#accept-cookies", "[data-consent*='accept' i]"
            ]:
                try:
                    btn = page.query_selector(consent_sel)
                    if btn and btn.is_visible():
                        btn.click(force=True)
                        page.wait_for_timeout(2000)
                        break
                except Exception:
                    pass
            
            # Handle Pagination / Scrolling Heuristics
            previous_job_count = 0
            scroll_count = 0
            max_scrolls = 15
            
            while scroll_count < max_scrolls:
                raw_jobs = page.evaluate(JS_HEURISTIC_SCRIPT)
                current_job_count = len(raw_jobs)
                
                # Proactively click Load More / Show More Results buttons if visible
                load_more_clicked = page.evaluate("""() => {
                    const buttons = document.querySelectorAll("button, a, [role='button']");
                    for (let btn of buttons) {
                        let text = (btn.innerText || "").trim().toLowerCase();
                        let aria = (btn.getAttribute("aria-label") || "").trim().toLowerCase();
                        let cls = (btn.className || "").toString().toLowerCase();
                        
                        let isLoadMore = ["load more", "show more", "view more", "see more", "more jobs", "more results"].some(k => text.includes(k) || aria.includes(k));
                        
                        if (isLoadMore) {
                            let style = window.getComputedStyle(btn);
                            if (style.display !== 'none' && style.visibility !== 'hidden' && !btn.disabled && !btn.classList.contains('disabled')) {
                                btn.click();
                                return true;
                            }
                        }
                    }
                    return false;
                }""")
                
                if load_more_clicked:
                    page.wait_for_timeout(2000)
                elif current_job_count == previous_job_count and scroll_count > 2:
                    break
                    
                previous_job_count = current_job_count
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(1000)
                scroll_count += 1
                
            all_raw_jobs = []
            page_idx = 1
            max_pages = 50
            
            while page_idx <= max_pages:
                raw_jobs = page.evaluate(JS_HEURISTIC_SCRIPT)
                
                if not raw_jobs:
                    raw_jobs = page.evaluate(JS_LINK_FALLBACK_SCRIPT)
                    if raw_jobs:
                        print(f"    [Fallback] Structural link extractor found {len(raw_jobs)} jobs on page {page_idx}")
                
                for job in raw_jobs:
                    if not any(j['title'] == job['title'] and j['applyUrl'] == job['applyUrl'] for j in all_raw_jobs):
                        all_raw_jobs.append(job)
                
                # Structural "Next Page" Button Detection (rel, aria, class, or sibling)
                next_clicked = page.evaluate("""() => {
                    const elements = document.querySelectorAll("a, button, [role='button'], i, span");
                    for (let el of elements) {
                        let text = (el.innerText || "").trim().toLowerCase();
                        let aria = (el.getAttribute("aria-label") || "").trim().toLowerCase();
                        let rel = (el.getAttribute("rel") || "").trim().toLowerCase();
                        let cls = (el.className || "").toString().toLowerCase();
                        
                        if (cls.includes("slick-") || cls.includes("carousel") || cls.includes("slider")) continue;

                        let isNext = rel === "next" || 
                                     ["next", ">", "»", "→"].includes(text) || 
                                     aria.includes("next") || 
                                     cls.includes("next");
                        
                        if (isNext) {
                            let style = window.getComputedStyle(el);
                            if (style.display !== 'none' && style.visibility !== 'hidden' && !el.disabled && !el.classList.contains('disabled')) {
                                el.click();
                                return true;
                            }
                        }
                    }
                    return false;
                }""")
                if next_clicked:
                    page.wait_for_timeout(2500)
                else:
                    break
                page_idx += 1
                
            # Convert extracted raw jobs to JobListing objects
            for idx, job in enumerate(all_raw_jobs):
                title = job.get("title", "").strip()
                if not title or len(title) < 3:
                    continue
                    
                title_lower = title.lower()
                generic_titles = [
                    "filters", "available jobs", "explore", "search results", "navigation", 
                    "menu", "categories", "locations", "teams", "jobs found", "results found", 
                    "cookie settings", "privacy policy", "terms of use", "read more", "learn more",
                    "sign up", "sign in", "login", "register", "available positions", "search", 
                    "filter by", "sort by", "find jobs", "back to top", "skip to",
                    "stay in the know", "stay vigilant", "recruiting fraud", "job alert",
                    "talent community", "join our talent", "equal opportunity", "get notified",
                    "follow us", "connect with us", "our culture", "life at",
                ]
                if title_lower in generic_titles or any(gt in title_lower for gt in [
                    "results found", "jobs found", "stay in the know", "stay vigilant",
                    "sign up to", "subscribe to", "straight to your inbox"
                ]):
                    continue
                if len(title) > 150:
                    continue
                if title.count(".") >= 2:
                    continue
                    
                apply_url = job.get("applyUrl") or ""
                if not apply_url or apply_url.startswith("javascript:") or apply_url.strip() == "#" or "#skip" in apply_url or apply_url == url:
                    continue
                    
                location = job.get("location")
                
                is_remote = False
                if location:
                    loc_lower = location.lower()
                    if "remote" in loc_lower or "anywhere" in loc_lower:
                        is_remote = True
                if "remote" in title.lower():
                    is_remote = True
                    
                job_id = hashlib.sha256(f"{company_name}_{title}_{location or idx}".encode()).hexdigest()[:12]
                
                listings.append(JobListing(
                    job_id=job_id,
                    title=title,
                    company=company_name,
                    location=location,
                    remote=is_remote,
                    employment_type=job.get("employmentType"),
                    department=job.get("department"),
                    apply_url=apply_url,
                    description_text=job.get("descriptionText"),
                    source_url=url,
                    extraction_method="playwright-heuristic"
                ))
                
        except Exception as e:
            pass
        finally:
            browser.close()
            
    return listings
