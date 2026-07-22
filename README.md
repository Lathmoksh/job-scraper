# Universal Job Scraper

A single-command, multi-tier job scraper that can extract job listings from **any** company career page — whether it uses a standard ATS platform or a completely custom-built website.

## How It Works

The scraper runs a **three-tier pipeline** in order of speed. It stops at the first tier that succeeds:

```
Step 0 — Replay a cached API call            (instant, no browser)
Step 1 — Known ATS fast-path REST APIs       (~1–3 seconds, no browser)
Step 2a — Live browser API interception      (~15–30 seconds)
Step 2b — Universal DOM heuristic            (~30–60 seconds, structural layout fallback)
```

Once jobs are fetched, they are stored in a local SQLite database (`jobs_tracker.db`) so the scraper can detect **new**, **updated**, and **closed** positions between runs.

---

## Supported Platforms (Fast-Path)

These are resolved via direct API calls — no browser required:

| Platform | Example Companies |
| :--- | :--- |
| **Greenhouse** | Anthropic, Notion, Figma, Sarvam AI |
| **Lever** | Netflix, Stripe |
| **Workday** | Adobe, Salesforce |
| **Ashby** | Linear, Loom |
| **Phenom People** | Cisco, T-Mobile |
| **BambooHR** | Small & mid-size companies |
| **Workable** | Startups |
| **SmartRecruiters** | Bosch, Lidl |
| **Recruitee** | Various European companies |
| **Schema.org / JSON-LD** | Any site with structured job markup |

For any other company (Goldman Sachs, Oracle, Zoom, BlackRock, etc.) the browser-based fallback handles it automatically.

---

## Deploying to Render (Free Cloud Web App)

This repository includes a full **FastAPI Web Application** with an interactive user interface and REST API endpoints.

### Steps to Deploy on Render:
1. Push this repository to **GitHub** or **GitLab**.
2. Log in to [Render.com](https://render.com) and click **New +** -> **Web Service**.
3. Connect your GitHub repository.
4. Select **Docker** as the Environment.
5. Click **Create Web Service**.

Render will automatically build the `Dockerfile` (which includes Playwright + Chromium) and give you a live URL where anyone can paste a career link and view/download the resulting JSON!

---

## Usage

### Basic — scrape a company career page

```bash
python scraper.py --url "https://careers.cisco.com/global/en"
```

This will:
- Default location filter to **India**
- Save results to `cisco_india_jobs.json`

### Filter by location and title

```bash
python scraper.py --url "https://www.anthropic.com/careers/jobs" --location bangalore --title engineer
```

### Scrape all jobs (no location filter)

```bash
python scraper.py --url "https://jobs.lever.co/stripe" --location all
```

### Force the browser (skip fast-path)

```bash
python scraper.py --url "https://careers.oracle.com/en/sites/jobsearch/jobs" --force-playwright
```

### Sort by date, output compact JSON

```bash
python scraper.py --url "https://careers.google.com/jobs/results" --sort-by date --compact
```

---

## All Options

| Flag | Description | Default |
| :--- | :--- | :--- |
| `--url` | Career page URL to scrape *(required)* | — |
| `--location` | Location filter keyword | `india` |
| `--title` | Job title keyword filter | — |
| `--department` | Department keyword filter | — |
| `--remote` | Show only remote jobs | `false` |
| `--after` | Jobs posted after date (`YYYY-MM-DD`) | — |
| `--before` | Jobs posted before date (`YYYY-MM-DD`) | — |
| `--sort-by` | Sort by: `title`, `location`, `date`, `company`, `department` | — |
| `--output` | Custom output filename | Auto-generated |
| `--db` | SQLite tracking database path | `jobs_tracker.db` |
| `--force-playwright` | Skip fast-path, go straight to browser | `false` |
| `--compact` | Write minified JSON | `false` |

---

## Example URLs to Try

```bash
# Standard ATS platforms (fast, no browser)
python scraper.py --url "https://boards.greenhouse.io/anthropic"
python scraper.py --url "https://jobs.lever.co/netflix"
python scraper.py --url "https://adobe.wd5.myworkdayjobs.com/en-US/external_experienced"
python scraper.py --url "https://cisco.wd5.myworkdayjobs.com/External"

# Company-hosted career pages (browser fallback)
python scraper.py --url "https://careers.oracle.com/en/sites/jobsearch/jobs"
python scraper.py --url "https://higher.gs.com/results"
python scraper.py --url "https://careers.zoom.us"
python scraper.py --url "https://careers.t-mobile.com/search-results"

# Embedded JSON / JSON-LD (fast-path)
python scraper.py --url "https://www.sarvam.ai/careers"
```

---

## Output Format

Each job in the output JSON has the following fields:

```json
{
  "job_id":           "a1b2c3d4e5f6",
  "title":            "Senior Software Engineer",
  "company":          "Cisco",
  "location":         "Bengaluru, Karnataka, India",
  "department":       "Engineering",
  "remote":           false,
  "employment_type":  "Full-time",
  "experience_level": null,
  "posted_at":        "2026-07-15",
  "apply_url":        "https://cisco.wd5.myworkdayjobs.com/...",
  "description_text": "...",
  "source_url":       "https://careers.cisco.com/global/en",
  "extracted_at":     "2026-07-22T04:49:00.000000+00:00Z",
  "extraction_method": "fast-path"
}
```

---

## Project Structure

```
company_scrapper/
│
├── scraper.py              # Main entry point & pipeline orchestrator
├── api_client.py           # Network interception & cached API replay
├── heuristic_json.py       # Universal JSON structure parser
├── tracker.py              # SQLite-based job change tracking
├── utils.py                # Shared helpers (text normalization, HTML cleaning)
├── requirements.txt
│
└── adapters/
    ├── fast_path.py        # ATS router + JSON-LD / embedded JSON parsing
    ├── playwright_fallback.py  # Headless browser DOM extraction
    ├── base.py             # JobListing dataclass
    ├── greenhouse.py
    ├── lever.py
    ├── workday.py
    ├── ashby.py
    ├── phenom_people.py
    ├── bamboohr.py
    ├── workable.py
    ├── smartrecruiters.py
    ├── recruitee.py
    └── schema_org.py
```

---

## How Change Tracking Works

Every time you run the scraper for a company, results are compared against the previous run stored in `jobs_tracker.db`:

```
New:       174   ← jobs that didn't exist last run
Updated:     3   ← jobs whose title/location changed
Closed:      2   ← jobs that disappeared from the listing
Unchanged:  40   ← jobs that are identical to last run
```

The final output JSON always contains the **current active set** (not just new jobs), filtered by your CLI flags.

---

## Limitations

- **Virtual scroll / canvas rendering**: Sites that recycle DOM nodes (React Virtualized) may not expose all jobs to the DOM extractor.
- **CAPTCHAs**: Cloudflare/Akamai bot protection may block headless browser access on heavily protected sites.
- **Login-gated listings**: Jobs hidden behind a sign-in wall cannot be scraped.
- **Location data completeness**: Some sites only show the location on the individual job detail page, not on the search listing page.
