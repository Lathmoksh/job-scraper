import json
import re
import urllib.parse
import requests
from typing import List, Dict, Any, Optional

from adapters.base import JobListing
from utils import clean_html, normalize_text, extract_company_name_from_url

INDIA_KEYWORDS = [
    "india", "bangalore", "bengaluru", "mumbai", "hyderabad",
    "pune", "chennai", "delhi", "gurgaon", "gurugram", "ncr",
    "noida", "kochi", "kolkata", "ahmedabad", "remote india",
    "anywhere india", "pan india", "in-"
]

def is_phenom_people(html_content: str, url: str) -> bool:
    """Check if page uses Phenom People platform."""
    if "eagerLoadRefineSearch" in html_content or "phApp = phApp ||" in html_content or "phenompeople.com" in html_content:
        return True
    return False

def extract_phapp_config(html_content: str) -> Dict[str, Any]:
    """Extract phApp config object from HTML script tags."""
    idx = html_content.find("phApp = phApp || {")
    if idx != -1:
        start_idx = html_content.find("{", idx)
        if start_idx != -1:
            brace_count = 0
            end_idx = -1
            for i in range(start_idx, len(html_content)):
                if html_content[i] == '{':
                    brace_count += 1
                elif html_content[i] == '}':
                    brace_count -= 1
                    if brace_count == 0:
                        end_idx = i + 1
                        break
            if end_idx != -1:
                try:
                    return json.loads(html_content[start_idx:end_idx])
                except Exception:
                    pass
    return {}

def parse_phenom_people(source_url: str, html_content: str = "", location_filter: Optional[str] = "india", max_jobs: int = 1000) -> List[JobListing]:
    """
    Paginate through Phenom People /widgets API and extract structured JobListing objects.
    Applies strict post-fetch location filtering.
    """
    company_name = extract_company_name_from_url(source_url)
    parsed_url = urllib.parse.urlparse(source_url)
    query_params = urllib.parse.parse_qs(parsed_url.query)
    
    url_location = query_params.get("l", query_params.get("location", [""]))[0]
    url_keywords = query_params.get("k", query_params.get("keywords", query_params.get("q", [""])))[0]
    
    # Use explicit location_filter if set, else fallback to URL parameter
    effective_loc = location_filter or url_location or "india"

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Referer": source_url
    }

    if not html_content:
        try:
            r = requests.get(source_url, headers=headers, timeout=10)
            if r.status_code == 200:
                html_content = r.text
        except Exception:
            pass

    ph_config = extract_phapp_config(html_content) if html_content else {}
    widget_url = ph_config.get("widgetApiEndpoint") or f"{parsed_url.scheme}://{parsed_url.netloc}/widgets"

    offset = 0
    size = 100
    total_hits = 10000
    all_raw_jobs = []

    while offset < total_hits and len(all_raw_jobs) < max_jobs:
        payload = {
            "lang": ph_config.get("locale", "en_us"),
            "deviceType": "desktop",
            "country": ph_config.get("country", ""),
            "pageName": "search-results",
            "ddoKey": "refineSearch",
            "sortBy": "",
            "from": offset,
            "jobs": True,
            "counts": True,
            "all_fields": ["category", "country", "state", "city", "type", "subCategory"],
            "size": size,
            "siteType": ph_config.get("siteType", "external"),
            "location": url_location or (effective_loc if effective_loc != "all" else ""),
            "keywords": url_keywords
        }

        try:
            r = requests.post(widget_url, json=payload, headers=headers, timeout=15)
            if r.status_code != 200:
                break
            
            resp_data = r.json()
            refine_data = resp_data.get("refineSearch", {})
            if not refine_data:
                # Some sites return data directly at top level
                refine_data = resp_data

            total_hits = refine_data.get("totalHits", total_hits)
            jobs_batch = refine_data.get("data", {}).get("jobs", [])
            
            if not jobs_batch:
                break

            all_raw_jobs.extend(jobs_batch)
            offset += size

            if len(jobs_batch) < size:
                break
        except Exception as e:
            print(f"[-] Phenom People API pagination error at offset {offset}: {e}")
            break

    # Convert raw Phenom jobs to JobListing objects
    listings = []
    for item in all_raw_jobs:
        title = item.get("title") or item.get("jobTitle")
        if not title:
            continue

        # Build clean location
        multi_loc = item.get("multi_location_array") or item.get("multi_location") or []
        clean_locs = []
        if isinstance(multi_loc, list) and multi_loc:
            for loc in multi_loc:
                if isinstance(loc, dict):
                    loc_val = loc.get("location") or loc.get("cityStateCountry") or loc.get("city")
                    if loc_val:
                        clean_locs.append(str(loc_val))
                elif isinstance(loc, str):
                    clean_locs.append(loc)

        if clean_locs:
            location_str = ", ".join(clean_locs)
        else:
            loc_parts = [item.get("city"), item.get("state"), item.get("country")]
            location_str = ", ".join(p for p in loc_parts if p) or item.get("location", "")

        country = item.get("country", "")
        city = item.get("city", "")

        apply_url = item.get("applyUrl") or item.get("jobUrl") or item.get("url")
        if apply_url and not apply_url.startswith("http"):
            apply_url = urllib.parse.urljoin(source_url, apply_url)
        if not apply_url:
            apply_url = source_url

        posted_at = item.get("postedDate") or item.get("dateCreated")
        department = item.get("category") or (item.get("multi_category")[0] if isinstance(item.get("multi_category"), list) and item.get("multi_category") else None)
        emp_type = item.get("type", "")
        desc = item.get("descriptionTeaser") or item.get("jobDescription", "")
        job_id = item.get("reqId") or item.get("jobId") or item.get("jobSeqNo")

        job_obj = JobListing(
            title=str(title).strip(),
            company=company_name,
            location=str(location_str).strip(),
            department=str(department).strip() if department else None,
            remote="remote" in str(location_str).lower() or "remote" in str(title).lower(),
            employment_type=str(emp_type).strip() if emp_type else "",
            posted_at=str(posted_at).strip() if posted_at else None,
            apply_url=str(apply_url).strip(),
            description_text=clean_html(str(desc)) if desc else None,
            job_id=str(job_id).strip() if job_id else None,
            source_url=source_url,
            extraction_method="phenom-api"
        )
        # Store metadata attributes for post-filtering
        job_obj.country_attr = str(country).lower()
        job_obj.city_attr = str(city).lower()
        listings.append(job_obj)

    # Apply strict location filtering
    if effective_loc and effective_loc.lower() != "all":
        loc_q = effective_loc.lower()
        filtered = []
        is_india = (loc_q == "india")
        
        for j in listings:
            loc_text = f"{j.location} {getattr(j, 'country_attr', '')} {getattr(j, 'city_attr', '')}".lower()
            title_text = j.title.lower()
            
            matched = False
            if is_india:
                for kw in INDIA_KEYWORDS:
                    if kw in loc_text or kw in title_text:
                        matched = True
                        break
            else:
                if loc_q in loc_text:
                    matched = True
                    
            if matched:
                filtered.append(j)
        return filtered

    return listings
