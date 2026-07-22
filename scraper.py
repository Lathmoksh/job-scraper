"""
Universal Job Scraper — Entry Point
====================================
Run this script with a company career page URL to extract all job listings.

Usage:
    python scraper.py --url "https://careers.adobe.com"
    python scraper.py --url "https://jobs.lever.co/anthropic" --location bangalore
    python scraper.py --url "https://greenhouse.io/embed/job_board?for=notion" --title engineer

Pipeline (in order of preference):
    Step 0 → Replay cached API (instant, no browser needed)
    Step 1 → Known ATS fast-path (Greenhouse, Lever, Workday, etc.)
    Step 2 → Live browser API interception + DOM heuristic fallback
"""

import argparse
import datetime
import json
import os
import sys
import urllib.parse
from urllib.parse import urlparse
from typing import List

from adapters.base import JobListing
from adapters.fast_path import scrape_fast_path
from adapters.playwright_fallback import scrape_playwright_fallback
from tracker import JobTracker
from utils import normalize_text, extract_company_name_from_url


# ─── India Location Aliases ────────────────────────────────────────────────────

INDIA_CITY_KEYWORDS = [
    "india", "bangalore", "bengaluru", "mumbai", "hyderabad",
    "pune", "chennai", "delhi", "gurgaon", "gurugram", "ncr",
    "noida", "kochi", "kolkata", "ahmedabad", "remote india",
    "anywhere india", "pan india", "in-"
]

# ATS domains that handle location filtering internally —
# we should NOT append ?location=India to these URLs.
ATS_MANAGED_DOMAINS = [
    "myworkdayjobs.com", "greenhouse.io", "lever.co", "ashbyhq.com",
    "workable.com", "bamboohr.com", "smartrecruiters.com",
    "amazon.jobs", "google.com"
]


# ─── Argument Parsing ──────────────────────────────────────────────────────────

def parse_args():
    parser = argparse.ArgumentParser(
        description="Universal Job Scraper — extracts job listings from any career page.",
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--url",            required=True,  help="Career page URL (e.g. https://careers.adobe.com)")
    parser.add_argument("--location",       default=None,   help="Location filter (default: india)")
    parser.add_argument("--title",          default=None,   help="Job title keyword filter (e.g. 'engineer')")
    parser.add_argument("--department",     default=None,   help="Department keyword filter")
    parser.add_argument("--remote",         action="store_true", help="Show only remote jobs")
    parser.add_argument("--after",          default=None,   help="Show jobs posted after this date (YYYY-MM-DD)")
    parser.add_argument("--before",         default=None,   help="Show jobs posted before this date (YYYY-MM-DD)")
    parser.add_argument("--sort-by",        choices=["title", "location", "date", "company", "department"],
                                            help="Sort output by field")
    parser.add_argument("--output",         default=None,   help="Output JSON filename (auto-generated if omitted)")
    parser.add_argument("--db",             default="jobs_tracker.db", help="SQLite database for change tracking")
    parser.add_argument("--force-playwright", action="store_true",
                                            help="Skip fast-path and force browser-based extraction")
    parser.add_argument("--max-pages",        type=int, default=50, help="Maximum pagination pages to scrape (default: 50)")
    parser.add_argument("--compact",        action="store_true", help="Write compact JSON (no pretty-printing)")
    return parser.parse_args()


# ─── Date Utilities ────────────────────────────────────────────────────────────

def parse_date(date_str: str) -> datetime.datetime:
    """Convert a date string to an aware UTC datetime. Returns min datetime on failure."""
    if not date_str:
        return datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
    try:
        import dateutil.parser
        dt = dateutil.parser.parse(date_str)
        return dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)
    except Exception:
        for fmt in ["%Y-%m-%d", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S"]:
            try:
                dt = datetime.datetime.strptime(date_str.split(".")[0].rstrip("Z"), fmt)
                return dt.replace(tzinfo=datetime.timezone.utc)
            except Exception:
                continue
    return datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)


# ─── Filtering & Sorting ───────────────────────────────────────────────────────

# Titles/locations that indicate the DOM heuristic grabbed a non-job element
# (e.g. a newsletter signup section or a legal disclaimer block).
GARBAGE_TITLES = [
    "stay in the know", "sign up", "subscribe", "newsletter", "stay vigilant",
    "recruiting fraud", "privacy policy", "terms of use", "cookie", "we use cookies",
    "join our talent", "talent community", "get notified", "job alert",
    "equal opportunity", "accommodation", "disability", "accessibility",
    "follow us", "connect with us", "our offices", "life at", "culture at"
]

GARBAGE_LOCATIONS = [
    "sign up to get", "straight to your inbox", "please stay alert",
    "your safety", "as a candidate", "get information on open",
    "recruiter communications", "job posts or recruiter"
]


def is_valid_job(job: JobListing) -> bool:
    """Return False if the listing looks like page content, not a real job."""
    title = (job.title or "").lower()
    location = (job.location or "")

    if any(kw in title for kw in GARBAGE_TITLES):
        return False
    if len(location) > 120:          # location field contains paragraph text
        return False
    if any(kw in location.lower() for kw in GARBAGE_LOCATIONS):
        return False
    if "." in title and len(title) > 60:  # title looks like a sentence
        return False
    return True


def filter_jobs(listings: List[JobListing], args) -> List[JobListing]:
    """Remove garbage entries then apply CLI filter flags."""

    # Remove DOM false-positives first
    jobs = [j for j in listings if is_valid_job(j)]

    # Title keyword filter
    if args.title:
        q = normalize_text(args.title)
        jobs = [j for j in jobs if q in normalize_text(j.title or "")]

    # Department filter
    if args.department:
        q = normalize_text(args.department)
        jobs = [j for j in jobs if q in normalize_text(j.department or "")]

    # Location filter
    if args.location and args.location.lower() != "all":
        q = normalize_text(args.location)
        is_india = "india" in q
        matched = []
        for j in jobs:
            loc = normalize_text(j.location or "")
            title = normalize_text(j.title or "")
            if is_india:
                if loc == "in" or any(kw in loc or kw in title for kw in INDIA_CITY_KEYWORDS):
                    matched.append(j)
            else:
                if q in loc:
                    matched.append(j)
        jobs = matched

    # Remote filter
    if args.remote:
        jobs = [j for j in jobs
                if j.remote
                or "remote" in normalize_text(j.location or "")
                or "remote" in normalize_text(j.title or "")]

    # Date range filters
    if args.after:
        try:
            limit = parse_date(args.after)
            jobs = [j for j in jobs if parse_date(j.posted_at) >= limit]
        except Exception:
            pass

    if args.before:
        try:
            limit = parse_date(args.before)
            jobs = [j for j in jobs if parse_date(j.posted_at) <= limit]
        except Exception:
            pass

    return jobs


def sort_jobs(listings: List[JobListing], sort_by: str) -> List[JobListing]:
    """Sort listings by the requested field."""
    if not sort_by:
        return listings
    key_map = {
        "title":      lambda j: (j.title or "").lower(),
        "location":   lambda j: (j.location or "").lower(),
        "company":    lambda j: (j.company or "").lower(),
        "department": lambda j: (j.department or "").lower(),
        "date":       lambda j: parse_date(j.posted_at),
    }
    if sort_by in key_map:
        reverse = (sort_by == "date")   # newest first
        listings.sort(key=key_map[sort_by], reverse=reverse)
    return listings


# ─── URL Helpers ───────────────────────────────────────────────────────────────

def enrich_url_with_location(url: str, location: str, parsed: urlparse) -> str:
    """
    Append ?location=<value> to the URL so WAF-protected sites (e.g. Zoom)
    show region-filtered results on first load.

    Rules:
    - Skip if the URL already has a location-related query parameter.
    - Skip if the domain is a managed ATS (they handle filtering internally).
    - Skip if the URL uses a #fragment (SPA hash-routing — query params after
      the hash are invisible to the server and usually to the JS router too).
    - Insert query params before the fragment, not after it.
    """
    LOCATION_KEYS = ["location", "l", "loc", "country", "region"]
    query_params = urllib.parse.parse_qs(parsed.query)

    already_has_location = any(k in query_params for k in LOCATION_KEYS)
    is_ats_domain        = any(d in parsed.netloc for d in ATS_MANAGED_DOMAINS)
    has_fragment         = bool(parsed.fragment)  # e.g. careers.company.com/jobs#positions

    if already_has_location or is_ats_domain or has_fragment:
        return url  # don't touch the URL

    # Build the base URL (without fragment) then append location param
    base = urllib.parse.urlunparse(parsed._replace(fragment=""))
    separator = "&" if parsed.query else "?"
    enriched = base + separator + urllib.parse.urlencode({"location": location.capitalize()})

    print(f"[*] Auto-enriched URL with location: {enriched}")
    return enriched


# ─── Main Pipeline ─────────────────────────────────────────────────────────────

def main():
    args = parse_args()
    url = args.url.strip()

    # Prepend https:// if protocol is missing
    if not url.startswith("http://") and not url.startswith("https://"):
        url = "https://" + url

    try:
        parsed_url = urlparse(url)
        if not parsed_url.netloc and not parsed_url.path:
            raise ValueError("Invalid URL format.")
    except Exception as e:
        print(f"[-] Invalid URL provided: {args.url}. Please provide a valid web address.", file=sys.stderr)
        sys.exit(1)

    query_params = urllib.parse.parse_qs(parsed_url.query)

    # Resolve effective location (CLI flag > URL param > default)
    url_location = query_params.get("l", query_params.get("location", [""]))[0]
    effective_location = args.location or url_location or "india"
    args.location = effective_location

    # Append ?location= to URL if helpful
    url = enrich_url_with_location(url, effective_location, parsed_url)
    parsed_url = urlparse(url)

    company_name = extract_company_name_from_url(url)
    print(f"\n[*] Starting scraper for: {company_name}")
    print(f"[*] URL:      {url}")
    print(f"[*] Location: {effective_location}\n")

    jobs = []
    method = ""

    # ── Step 0: Replay a previously discovered API (fastest path) ──────────────
    if not args.force_playwright:
        print("[*] Step 0 — Checking cached API replays...")
        try:
            from api_client import JobApiClient
            client = JobApiClient()
            client._location_filter = effective_location
            jobs = client.scrape(url, force_discovery=False)
            if jobs:
                method = "cached-api"
        except Exception as e:
            print(f"[-]   Cache check failed: {e}")

    # ── Step 1: Known ATS fast-path (no browser required) ─────────────────────
    if not jobs and not args.force_playwright:
        print("[*] Step 1 — Trying fast-path ATS adapters...")
        try:
            jobs = scrape_fast_path(url, location_filter=effective_location)
            if jobs:
                method = "fast-path"
                print(f"[+]   Fast-path found {len(jobs)} jobs.")
        except Exception as e:
            print(f"[-]   Fast-path error: {e}")

    # ── Step 2: Browser-based extraction (live intercept + DOM heuristic) ──────
    if not jobs:
        print("[*] Step 2 — Launching headless browser...")

        # 2a: Live API interception while the page loads
        try:
            from api_client import JobApiClient
            client = JobApiClient()
            client._location_filter = effective_location
            jobs = client.scrape(url, force_discovery=True)
            if jobs:
                method = "intercepted-api"
                print(f"[+]   Intercepted live API, got {len(jobs)} jobs.")
        except Exception as e:
            print(f"[-]   Live intercept error: {e}")

        # 2b: DOM heuristic — card/link extraction from rendered HTML
        if not jobs or len(jobs) < 2:
            try:
                dom_jobs = scrape_playwright_fallback(url, max_pages=getattr(args, 'max_pages', 50))
                if dom_jobs and len(dom_jobs) > len(jobs):
                    jobs = dom_jobs
                    method = "dom-heuristic"
                    print(f"[+]   DOM heuristic found {len(jobs)} jobs.")
            except Exception as e:
                print(f"[-]   DOM heuristic notice: {e}")

    if not jobs:
        print("\n[-] No jobs found. The site may require manual inspection.\n")
        sys.exit(0)

    # ── Step 3: Track changes in SQLite + apply filters ───────────────────────
    company_name = jobs[0].company or company_name
    print(f"\n[*] Step 3 — Updating tracker database ({args.db})...")
    tracker = JobTracker(args.db)
    changes = tracker.process_listings(jobs, company_name)

    print(f"    New:       {len(changes['new'])}")
    print(f"    Updated:   {len(changes['updated'])}")
    print(f"    Closed:    {len(changes['closed'])}")
    print(f"    Unchanged: {len(changes['unchanged'])}")

    active_jobs = tracker.get_active_listings(company_name)
    print(f"\n[+] Total active jobs for {company_name}: {len(active_jobs)}")

    # Apply filters and sort
    final_jobs = filter_jobs(active_jobs, args)
    final_jobs = sort_jobs(final_jobs, args.sort_by)
    print(f"[+] Filtered down to {len(final_jobs)} jobs.\n")

    # ── Output ─────────────────────────────────────────────────────────────────
    if not args.output:
        parts = [company_name.lower()]
        if args.location:
            parts.append(args.location.lower().replace(" ", "_"))
        if args.title:
            parts.append(args.title.lower().replace(" ", "_"))
        parts.append("jobs.json")
        args.output = "_".join(parts)

    output_path = os.path.join(os.getcwd(), args.output)
    indent = None if args.compact else 2

    try:
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump([j.to_dict() for j in final_jobs], f, indent=indent, ensure_ascii=False)
        print(f"[+] Saved to: {output_path}")
    except Exception as e:
        print(f"[-] Could not write output: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
