import re
import json
import requests
import hashlib
import datetime
from urllib.parse import urlparse, urljoin
from bs4 import BeautifulSoup
from typing import List, Tuple, Optional

from adapters.base import JobListing
from utils import clean_html, normalize_text, extract_company_name_from_url
from adapters.phenom_people import is_phenom_people, parse_phenom_people

# Common Workday redirect endpoints
COMMON_WD_DOMAINS = [
    ".wd1.myworkdayjobs.com",
    ".wd3.myworkdayjobs.com",
    ".wd5.myworkdayjobs.com",
    ".wd7.myworkdayjobs.com",
    ".wd9.myworkdayjobs.com",
    ".myworkdayjobs.com",
]

def extract_ats_from_url(url: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Check if a URL points directly to a known ATS platform.
    Returns (ats_type, company_token).
    """
    parsed = urlparse(url)
    domain = parsed.netloc.lower()
    path = parsed.path.strip("/")
    
    # 1. Greenhouse
    if "greenhouse.io" in domain:
        if "for=" in parsed.query:
            match = re.search(r'for=([^&]+)', parsed.query)
            if match:
                return "greenhouse", match.group(1)
        path_parts = [p for p in path.split('/') if p]
        if path_parts:
            if path_parts[0] == 'embed' and len(path_parts) > 2:
                return "greenhouse", path_parts[2]
            return "greenhouse", path_parts[-1]
            
    # 2. Lever
    if "lever.co" in domain:
        path_parts = [p for p in path.split('/') if p]
        if path_parts:
            return "lever", path_parts[0]
            
    # 3. Ashby
    if "ashbyhq.com" in domain:
        path_parts = [p for p in path.split('/') if p]
        if path_parts:
            return "ashby", path_parts[-1]
            
    # 4. Workable
    if "workable.com" in domain:
        path_parts = [p for p in path.split('/') if p]
        if path_parts:
            return "workable", path_parts[0]
            
    # 5. Recruitee
    if "recruitee.com" in domain:
        parts = domain.split('.')
        if len(parts) >= 3:
            return "recruitee", parts[0]
            
    # 6. Smartrecruiters
    if "smartrecruiters.com" in domain:
        path_parts = [p for p in path.split('/') if p]
        if path_parts:
            return "smartrecruiters", path_parts[0]
            
    # 7. BambooHR
    if "bamboohr.com" in domain:
        parts = domain.split('.')
        if len(parts) >= 3:
            return "bamboohr", parts[0]
            
    # 8. Workday
    if "myworkdayjobs.com" in domain:
        parts = domain.split('.')
        tenant = parts[0] if len(parts) >= 3 else None
        path_parts = [p for p in path.split('/') if p]
        site = "External"
        for part in path_parts:
            if re.match(r'^[a-z]{2}(?:-[A-Z]{2})?$', part) or re.match(r'^[a-z]{2}_[A-Z]{2}$', part):
                continue
            site = part
            break
        return "workday", f"{tenant}||{site}"
        
    return None, None

def detect_ats_from_html(html_content: str, final_url: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Scan HTML content and URL for links/references to known ATS systems.
    """
    ats, token = extract_ats_from_url(final_url)
    if ats:
        return ats, token
        
    # Search for embed scripts or links in HTML
    gh_match = re.search(r'greenhouse\.io/embed/job_board\?(?:[a-zA-Z0-9_=&-]+)?for=([a-zA-Z0-9_-]+)', html_content, re.IGNORECASE)
    if gh_match:
        return "greenhouse", gh_match.group(1)
        
    gh_link_match = re.search(r'boards\.greenhouse\.io/([a-zA-Z0-9_-]+)', html_content, re.IGNORECASE)
    if gh_link_match:
        return "greenhouse", gh_link_match.group(1)
        
    lever_match = re.search(r'jobs\.lever\.co/([a-zA-Z0-9_-]+)', html_content, re.IGNORECASE)
    if lever_match:
        return "lever", lever_match.group(1)
        
    ashby_match = re.search(r'ashbyhq\.com/embed/job-board/([a-zA-Z0-9_-]+)', html_content, re.IGNORECASE)
    if not ashby_match:
        ashby_match = re.search(r'jobs\.ashbyhq\.com/([a-zA-Z0-9_-]+)', html_content, re.IGNORECASE)
    if ashby_match:
        return "ashby", ashby_match.group(1)
        
    workable_match = re.search(r'apply\.workable\.com/([a-zA-Z0-9_-]+)', html_content, re.IGNORECASE)
    if workable_match:
        return "workable", workable_match.group(1)
        
    recruitee_match = re.search(r'([a-zA-Z0-9_-]+)\.recruitee\.com', html_content, re.IGNORECASE)
    if recruitee_match:
        return "recruitee", recruitee_match.group(1)
        
    sr_match = re.search(r'smartrecruiters\.com/([a-zA-Z0-9_-]+)', html_content, re.IGNORECASE)
    if sr_match:
        return "smartrecruiters", sr_match.group(1)
        
    bamboo_match = re.search(r'([a-zA-Z0-9_-]+)\.bamboohr\.com', html_content, re.IGNORECASE)
    if bamboo_match:
        return "bamboohr", bamboo_match.group(1)
        
    workday_match = re.search(r'([a-zA-Z0-9_-]+)\.myworkdayjobs\.com', html_content, re.IGNORECASE)
    if workday_match:
        site_match = re.search(r'([a-zA-Z0-9_-]+)\.myworkdayjobs\.com/([a-zA-Z0-9_-]+)', html_content, re.IGNORECASE)
        site = site_match.group(2) if site_match else "External"
        return "workday", f"{workday_match.group(1)}||{site}"
        
    amazon_match = re.search(r'amazon\.jobs', html_content, re.IGNORECASE)
    if amazon_match:
        return "amazon", "amazon"

    # Phenom People — detected by platform fingerprints in page source
    if any(sig in html_content for sig in [
        "eagerLoadRefineSearch", "phApp = phApp ||", "phenompeople.com"
    ]):
        return "phenom_people", final_url

    return None, None

# ----------------- Specific API Parsers -----------------

def parse_greenhouse(company: str, source_url: str) -> List[JobListing]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{company}/jobs?content=true"
    headers = {"User-Agent": "Mozilla/5.0"}
    r = requests.get(url, headers=headers, timeout=10)
    r.raise_for_status()
    data = r.json()
    jobs = data.get("jobs", [])
    listings = []
    
    for job in jobs:
        job_id = str(job.get("id"))
        title = job.get("title", "")
        
        depts = [d.get("name") for d in job.get("departments", []) if d.get("name")]
        department = ", ".join(depts) if depts else None
        
        offices = []
        for o in job.get("offices", []):
            loc = o.get("location") or o.get("name")
            if loc:
                offices.append(loc)
        location = ", ".join(offices) if offices else None
        
        is_remote = False
        if location:
            loc_lower = location.lower()
            if any(k in loc_lower for k in ["remote", "telecommute", "anywhere"]):
                is_remote = True
        if "remote" in title.lower():
            is_remote = True
            
        desc = clean_html(job.get("content", ""))
        apply_url = job.get("absolute_url") or source_url
        
        listings.append(JobListing(
            job_id=job_id,
            title=title,
            company=company.capitalize(),
            location=location,
            department=department,
            remote=is_remote,
            apply_url=apply_url,
            description_text=desc,
            source_url=source_url,
            posted_at=job.get("updated_at"),
            extraction_method="fast-path-api"
        ))
    return listings

def parse_lever(company: str, source_url: str) -> List[JobListing]:
    url = f"https://api.lever.co/v0/postings/{company}"
    headers = {"User-Agent": "Mozilla/5.0"}
    r = requests.get(url, headers=headers, timeout=10)
    r.raise_for_status()
    jobs = r.json()
    listings = []
    
    for job in jobs:
        job_id = str(job.get("id"))
        title = job.get("text", "")
        
        categories = job.get("categories", {})
        location = categories.get("location")
        department = categories.get("department") or categories.get("team")
        commitment = categories.get("commitment")
        
        is_remote = False
        if location:
            loc_lower = location.lower()
            if any(k in loc_lower for k in ["remote", "telecommute", "anywhere"]):
                is_remote = True
        if "remote" in title.lower():
            is_remote = True
            
        desc = clean_html(job.get("descriptionHtml", ""))
        apply_url = job.get("applyUrl") or source_url
        
        listings.append(JobListing(
            job_id=job_id,
            title=title,
            company=company.capitalize(),
            location=location,
            department=department,
            remote=is_remote,
            employment_type=commitment,
            apply_url=apply_url,
            description_text=desc,
            source_url=source_url,
            posted_at=str(job.get("createdAt")),
            extraction_method="fast-path-api"
        ))
    return listings

def parse_ashby(company: str, source_url: str) -> List[JobListing]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{company}?includeCompensation=true"
    headers = {"User-Agent": "Mozilla/5.0"}
    r = requests.get(url, headers=headers, timeout=10)
    r.raise_for_status()
    data = r.json()
    jobs = data.get("jobs", [])
    listings = []
    
    for job in jobs:
        job_id = str(job.get("id"))
        title = job.get("title", "")
        location = job.get("location")
        department = job.get("department")
        employment_type = job.get("employmentType")
        
        is_remote = False
        if location:
            loc_lower = location.lower()
            if any(k in loc_lower for k in ["remote", "telecommute", "anywhere"]):
                is_remote = True
        if "remote" in title.lower():
            is_remote = True
            
        desc = clean_html(job.get("descriptionHtml", ""))
        apply_url = job.get("applyUrl") or source_url
        
        listings.append(JobListing(
            job_id=job_id,
            title=title,
            company=company.capitalize(),
            location=location,
            department=department,
            remote=is_remote,
            employment_type=employment_type,
            apply_url=apply_url,
            description_text=desc,
            source_url=source_url,
            posted_at=job.get("publishedAt"),
            extraction_method="fast-path-api"
        ))
    return listings

def parse_workable(company: str, source_url: str) -> List[JobListing]:
    url = f"https://apply.workable.com/api/v1/widget/accounts/{company}"
    headers = {"User-Agent": "Mozilla/5.0"}
    r = requests.get(url, headers=headers, timeout=10)
    r.raise_for_status()
    data = r.json()
    
    jobs = []
    if isinstance(data, list):
        jobs = data
    elif isinstance(data, dict):
        jobs = data.get("jobs", [])
        
    listings = []
    for job in jobs:
        shortcode = job.get("shortcode") or job.get("id")
        job_id = str(shortcode)
        title = job.get("title", "")
        department = job.get("department")
        
        loc_data = job.get("location", {})
        location_parts = []
        if isinstance(loc_data, dict):
            for k in ["city", "region", "country"]:
                val = loc_data.get(k)
                if val:
                    location_parts.append(val)
            location = ", ".join(location_parts) if location_parts else None
        else:
            location = str(loc_data)
            
        workplace = job.get("workplace", "")
        is_remote = (workplace == "remote")
        if location and not is_remote:
            if "remote" in location.lower() or "anywhere" in location.lower():
                is_remote = True
        if "remote" in title.lower():
            is_remote = True
            
        # Get details to fetch full description
        desc_text = ""
        try:
            detail_url = f"https://apply.workable.com/api/v1/widget/jobs/{shortcode}"
            detail_r = requests.get(detail_url, headers=headers, timeout=5)
            if detail_r.status_code == 200:
                detail_data = detail_r.json()
                desc_html = detail_data.get("description", "") + "\n" + detail_data.get("requirements", "")
                desc_text = clean_html(desc_html)
        except Exception:
            desc_text = clean_html(job.get("description", ""))
            
        apply_url = f"https://apply.workable.com/j/{shortcode}"
        
        listings.append(JobListing(
            job_id=job_id,
            title=title,
            company=company.capitalize(),
            location=location,
            department=department,
            remote=is_remote,
            apply_url=apply_url,
            description_text=desc_text,
            source_url=source_url,
            posted_at=job.get("published"),
            extraction_method="fast-path-api"
        ))
    return listings

def parse_recruitee(company: str, source_url: str) -> List[JobListing]:
    url = f"https://{company}.recruitee.com/api/offers"
    headers = {"User-Agent": "Mozilla/5.0"}
    r = requests.get(url, headers=headers, timeout=10)
    r.raise_for_status()
    data = r.json()
    offers = data.get("offers", [])
    listings = []
    
    for offer in offers:
        job_id = str(offer.get("id"))
        title = offer.get("title", "")
        department = offer.get("department")
        location = offer.get("location") or offer.get("city")
        
        is_remote = offer.get("remote", False)
        if location and not is_remote:
            if "remote" in location.lower() or "anywhere" in location.lower():
                is_remote = True
        if "remote" in title.lower():
            is_remote = True
            
        desc = clean_html(offer.get("description", "") + "\n" + offer.get("requirements", ""))
        apply_url = offer.get("careers_url") or source_url
        
        listings.append(JobListing(
            job_id=job_id,
            title=title,
            company=company.capitalize(),
            location=location,
            department=department,
            remote=is_remote,
            employment_type=offer.get("employment_type"),
            apply_url=apply_url,
            description_text=desc,
            source_url=source_url,
            posted_at=offer.get("created_at"),
            extraction_method="fast-path-api"
        ))
    return listings

def parse_smartrecruiters(company: str, source_url: str) -> List[JobListing]:
    url = f"https://api.smartrecruiters.com/v1/companies/{company}/postings"
    headers = {"User-Agent": "Mozilla/5.0"}
    r = requests.get(url, headers=headers, timeout=10)
    r.raise_for_status()
    data = r.json()
    postings = data.get("content", [])
    listings = []
    
    for post in postings:
        job_id = str(post.get("id"))
        title = post.get("name", "")
        
        dept_data = post.get("department", {})
        department = dept_data.get("label") if isinstance(dept_data, dict) else None
        
        loc_data = post.get("location", {})
        location_parts = []
        if isinstance(loc_data, dict):
            for k in ["city", "region", "country"]:
                val = loc_data.get(k)
                if val:
                    location_parts.append(val)
            location = ", ".join(location_parts) if location_parts else None
        else:
            location = str(loc_data)
            
        is_remote = False
        if isinstance(loc_data, dict) and loc_data.get("remote") is True:
            is_remote = True
        elif location:
            if "remote" in location.lower() or "anywhere" in location.lower():
                is_remote = True
        if "remote" in title.lower():
            is_remote = True
            
        desc_text = ""
        # Fetch detailed posting for description
        try:
            detail_url = f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{job_id}"
            detail_r = requests.get(detail_url, headers=headers, timeout=5)
            if detail_r.status_code == 200:
                detail_data = detail_r.json()
                sections = detail_data.get("jobAd", {})
                desc_parts = []
                for sec in ["sections", "qualifications"]:
                    sec_data = sections.get(sec, {})
                    if isinstance(sec_data, dict):
                        for k, v in sec_data.items():
                            if isinstance(v, dict) and v.get("text"):
                                desc_parts.append(v.get("text"))
                desc_text = clean_html("\n".join(desc_parts))
        except Exception:
            pass
            
        apply_url = f"https://jobs.smartrecruiters.com/{company}/{job_id}"
        commitment = post.get("typeOfEmployment", {}).get("label")
        
        listings.append(JobListing(
            job_id=job_id,
            title=title,
            company=company.capitalize(),
            location=location,
            department=department,
            remote=is_remote,
            employment_type=commitment,
            apply_url=apply_url,
            description_text=desc_text,
            source_url=source_url,
            posted_at=post.get("releasedDate"),
            extraction_method="fast-path-api"
        ))
    return listings

def parse_bamboohr(company: str, source_url: str) -> List[JobListing]:
    url = f"https://{company}.bamboohr.com/jobs/list.php?type=json"
    headers = {"User-Agent": "Mozilla/5.0"}
    r = requests.get(url, headers=headers, timeout=10)
    r.raise_for_status()
    jobs = r.json()
    listings = []
    
    for job in jobs:
        job_id = str(job.get("id"))
        title = job.get("title", "")
        department = job.get("department")
        
        loc_data = job.get("location", {})
        location_parts = []
        if isinstance(loc_data, dict):
            for k in ["city", "state", "country"]:
                val = loc_data.get(k)
                if val:
                    location_parts.append(val)
            location = ", ".join(location_parts) if location_parts else None
        else:
            location = str(loc_data)
            
        is_remote = False
        if location:
            if "remote" in location.lower() or "anywhere" in location.lower():
                is_remote = True
        if "remote" in title.lower():
            is_remote = True
            
        desc = clean_html(job.get("description", ""))
        apply_url = f"https://{company}.bamboohr.com/jobs/view.php?id={job_id}"
        
        listings.append(JobListing(
            job_id=job_id,
            title=title,
            company=company.capitalize(),
            location=location,
            department=department,
            remote=is_remote,
            employment_type=job.get("category"),
            apply_url=apply_url,
            description_text=desc,
            source_url=source_url,
            extraction_method="fast-path-api"
        ))
    return listings

def parse_workday(tenant_site: str, source_url: str) -> List[JobListing]:
    tenant, site = tenant_site.split("||")
    # Resolve domain if it redirects
    domain = None
    for suffix in COMMON_WD_DOMAINS:
        candidate_domain = f"{tenant}{suffix}"
        try:
            r = requests.get(f"https://{candidate_domain}", timeout=5, allow_redirects=True)
            if r.status_code == 200:
                domain = urlparse(r.url).netloc
                break
        except Exception:
            continue
            
    if not domain:
        domain = f"{tenant}.myworkdayjobs.com"
        
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Content-Type": "application/json",
        "Accept": "application/json"
    }
    
    listings = []
    limit = 20
    offset = 0
    total = 10000
    
    while offset < total:
        api_url = f"https://{domain}/wday/cxs/{tenant}/{site}/jobs"
        payload = {
            "appliedFacets": {},
            "limit": limit,
            "offset": offset,
            "searchText": ""
        }
        
        try:
            r = requests.post(api_url, json=payload, headers=headers, timeout=10)
            if r.status_code != 200:
                break
            data = r.json()
            total = data.get("total", 0)
            postings = data.get("jobPostings", [])
            
            if not postings:
                break
                
            for post in postings:
                title = post.get("title", "")
                external_path = post.get("externalPath", "")
                
                # Extract req id or default from external_path
                job_id = None
                req_id_match = re.search(r'_([A-Za-z0-9]+)$', external_path)
                if req_id_match:
                    job_id = req_id_match.group(1)
                else:
                    job_id = external_path.split('/')[-1]
                    
                location = post.get("locationsText")
                posted_on_text = post.get("postedOn")
                
                is_remote = False
                if location:
                    if "remote" in location.lower() or "anywhere" in location.lower():
                        is_remote = True
                if "remote" in title.lower():
                    is_remote = True
                    
                apply_url = f"https://{domain}/{site}{external_path}"
                detail_url = f"https://{domain}/wday/cxs/{tenant}/{site}{external_path}"
                
                desc_text = ""
                posted_at = None
                employment_type = None
                
                # Try fetching detail info
                try:
                    detail_r = requests.get(detail_url, headers=headers, timeout=5)
                    if detail_r.status_code == 200:
                        job_info = detail_r.json().get("jobPostingInfo", {})
                        desc_text = clean_html(job_info.get("jobDescription", ""))
                        posted_at = job_info.get("postedOn")
                        employment_type = job_info.get("timeType")
                        if job_info.get("jobReqId"):
                            job_id = job_info.get("jobReqId")
                except Exception:
                    pass
                    
                listings.append(JobListing(
                    job_id=job_id,
                    title=title,
                    company=tenant.capitalize(),
                    location=location,
                    remote=is_remote,
                    employment_type=employment_type,
                    apply_url=apply_url,
                    description_text=desc_text,
                    source_url=source_url,
                    posted_at=posted_at or posted_on_text,
                    extraction_method="fast-path-api"
                ))
        except Exception:
            break
            
        offset += limit
        
    return listings

# ----------------- Fallback Fast Parsers -----------------

def parse_schema_org(soup: BeautifulSoup, source_url: str) -> List[JobListing]:
    scripts = soup.find_all("script", type="application/ld+json")
    job_postings = []
    
    def extract_nodes(data, results):
        if isinstance(data, dict):
            ctx_type = data.get("@type", "")
            types = ctx_type if isinstance(ctx_type, list) else [ctx_type]
            if any(t == "JobPosting" for t in types):
                results.append(data)
            if "@graph" in data and isinstance(data["@graph"], list):
                for node in data["@graph"]:
                    extract_nodes(node, results)
        elif isinstance(data, list):
            for item in data:
                extract_nodes(item, results)

    for script in scripts:
        try:
            content = script.string
            if not content:
                continue
            content = content.strip().lstrip("<!--").rstrip("-->").strip()
            ld_data = json.loads(content)
            extract_nodes(ld_data, job_postings)
        except Exception:
            continue
            
    company_name = extract_company_name_from_url(source_url)
    
    listings = []
    for idx, post in enumerate(job_postings):
        title = post.get("title", "")
        if not title:
            continue
            
        # Parse location
        location = None
        loc_data = post.get("jobLocation")
        if isinstance(loc_data, list) and loc_data:
            loc_data = loc_data[0]
        if isinstance(loc_data, dict):
            address = loc_data.get("address")
            if isinstance(address, dict):
                parts = [address.get(k) for k in ["addressLocality", "addressRegion", "addressCountry"] if address.get(k)]
                location = ", ".join(parts) if parts else None
            elif isinstance(address, str):
                location = address
        elif isinstance(loc_data, str):
            location = loc_data
            
        is_remote = False
        if post.get("jobLocationType") == "TELECOMMUTE":
            is_remote = True
        elif location:
            if "remote" in location.lower() or "anywhere" in location.lower():
                is_remote = True
        if "remote" in title.lower():
            is_remote = True
            
        desc = clean_html(post.get("description", ""))
        apply_url = post.get("url") or post.get("directApplyLink") or source_url
        
        identifier = post.get("identifier")
        job_id = None
        if isinstance(identifier, dict):
            job_id = identifier.get("value")
        elif isinstance(identifier, str):
            job_id = identifier
        if not job_id:
            job_id = hashlib.sha256(f"{title}_{location}_{idx}".encode()).hexdigest()[:12]
            
        employment_type = post.get("employmentType")
        if isinstance(employment_type, list) and employment_type:
            employment_type = employment_type[0]
            
        listings.append(JobListing(
            job_id=str(job_id),
            title=title,
            company=company_name,
            location=location,
            remote=is_remote,
            employment_type=str(employment_type) if employment_type else None,
            apply_url=apply_url,
            description_text=desc,
            source_url=source_url,
            posted_at=post.get("datePosted"),
            extraction_method="fast-path-api"
        ))
        
    return listings

def parse_embedded_json(html_content: str, source_url: str) -> List[JobListing]:
    # Check for Phenom People eagerLoadRefineSearch
    if "eagerLoadRefineSearch" in html_content:
        idx = html_content.find("eagerLoadRefineSearch")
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
                    from heuristic_json import parse_heuristic_json
                    data = json.loads(html_content[start_idx:end_idx])
                    jobs = parse_heuristic_json(data, source_url)
                    if jobs:
                        return jobs
                except Exception:
                    pass

    # Look for common inline JSON variable structures
    patterns = [
        r'(?:window\.)?(?:__INITIAL_STATE__|__DATA__|jobs|postings)\s*=\s*(\{.*?\});',
        r'(?:window\.)?(?:__INITIAL_STATE__|__DATA__|jobs|postings)\s*=\s*(\[.*?\]);'
    ]
    
    company_name = extract_company_name_from_url(source_url)
    
    for pat in patterns:
        for match in re.finditer(pat, html_content, re.DOTALL):
            try:
                json_str = match.group(1).strip()
                data = json.loads(json_str)
                
                # Look recursively for a list of job-like structures
                jobs_list = []
                def scan(obj):
                    if isinstance(obj, list):
                        # check if it looks like a job listing list (has fields like title, jobtitle, id, postingId etc)
                        if obj and isinstance(obj[0], dict) and any(k in obj[0] for k in ["title", "jobTitle", "id", "requisitionId"]):
                            jobs_list.extend(obj)
                            return
                        for item in obj:
                            scan(item)
                    elif isinstance(obj, dict):
                        for k, v in obj.items():
                            if k.lower() in ["jobs", "postings", "listings"] and isinstance(v, list):
                                jobs_list.extend(v)
                            else:
                                scan(v)
                                
                scan(data)
                
                if jobs_list:
                    listings = []
                    for idx, job in enumerate(jobs_list):
                        title = job.get("title") or job.get("jobTitle") or job.get("name")
                        if not title:
                            continue
                        job_id = str(job.get("id") or job.get("postingId") or job.get("jobId") or job.get("requisitionId") or idx)
                        
                        location = job.get("location")
                        if isinstance(location, dict):
                            location = location.get("name") or location.get("city")
                        location = str(location) if location else None
                        
                        is_remote = False
                        if location:
                            if "remote" in location.lower() or "anywhere" in location.lower():
                                is_remote = True
                        if "remote" in title.lower() or job.get("remote") is True or job.get("isRemote") is True:
                            is_remote = True
                            
                        desc = clean_html(job.get("description") or job.get("descriptionHtml") or "")
                        apply_url = job.get("applyUrl") or job.get("url") or source_url
                        
                        listings.append(JobListing(
                            job_id=job_id,
                            title=title,
                            company=company_name,
                            location=location,
                            remote=is_remote,
                            apply_url=apply_url,
                            description_text=desc,
                            source_url=source_url,
                            extraction_method="fast-path-api"
                        ))
                    if listings:
                        return listings
            except Exception:
                continue
    return []

def parse_static_html(soup: BeautifulSoup, source_url: str) -> List[JobListing]:
    # Find all <a> tags looking like job details/apply links
    job_links = []
    for a in soup.find_all("a", href=True):
        href = a["href"].lower()
        text = a.get_text(strip=True).lower()
        
        # Avoid external/common non-recruitment links
        if any(dom in href for dom in ["newsroom.", "facebook.com", "twitter.com", "linkedin.com", "instagram.com", "youtube.com"]):
            continue
            
        if any(k in href for k in ["/job/", "/jobs/", "/careers/", "/apply/", "/posting/"]) or \
           any(k in text for k in ["apply", "view job", "view opening"]):
            job_links.append(a)
            
    if not job_links:
        return []
        
    # Group these links by their common parent elements
    parent_map = {}
    for a in job_links:
        parent = a.parent
        for _ in range(3):
            if not parent:
                break
            class_str = ".".join(parent.get("class", []))
            key = f"{parent.name}.{class_str}"
            if key not in parent_map:
                parent_map[key] = []
            parent_map[key].append((parent, a))
            parent = parent.parent
            
    best_key = None
    best_list = []
    for key, items in parent_map.items():
        seen_parents = set()
        unique_items = []
        for p, a in items:
            if p not in seen_parents:
                seen_parents.add(p)
                unique_items.append((p, a))
        if len(unique_items) >= 3 and len(unique_items) > len(best_list):
            best_key = key
            best_list = unique_items
            
    listings = []
    company_name = extract_company_name_from_url(source_url)
    
    for idx, (card, link) in enumerate(best_list):
        title = link.get_text(strip=True)
        if len(title) < 5 or title.lower() in ["apply", "view", "details", "read more", "learn more", "read", "more", "learn", "share", "careers", "jobs"]:
            headings = card.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "strong"])
            if headings:
                title = headings[0].get_text(strip=True)
            else:
                continue
                
        if len(title) < 5 or title.lower() in ["apply", "view", "details", "read more", "learn more", "read", "more", "learn", "share", "careers", "jobs"]:
            continue
            
        apply_url = link["href"]
        if not apply_url.startswith("http"):
            apply_url = urljoin(source_url, apply_url)
            
        card_text = card.get_text(" ", strip=True)
        clean_text = card_text.replace(title, "")
        
        # Location extraction
        location = None
        parts = [p.strip() for p in re.split(r'[|•\-\n]', clean_text) if p.strip()]
        for p in parts:
            p_lower = p.lower()
            if any(k in p_lower for k in ["india", "remote", "hybrid", "london", "york", "francisco", "bengaluru", "bangalore", "germany", "singapore"]):
                location = p
                break
        if not location and parts:
            location = parts[0]
            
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
            apply_url=apply_url,
            description_text=card_text,
            source_url=source_url,
            extraction_method="fast-path-html"
        ))
        
    return listings

def parse_amazon(company: str, source_url: str) -> List[JobListing]:
    parsed = urlparse(source_url)
    query_params = parsed.query
    
    limit = 100
    offset = 0
    total = 10000
    listings = []
    
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    
    while offset < total and offset < 1000:
        api_url = f"https://www.amazon.jobs/en/search.json?offset={offset}&result_limit={limit}"
        if query_params:
            api_url += f"&{query_params}"
            
        r = requests.get(api_url, headers=headers, timeout=10)
        if r.status_code != 200:
            break
            
        data = r.json()
        total = data.get("hits", 0)
        jobs = data.get("jobs", [])
        
        if not jobs:
            break
            
        for job in jobs:
            job_id = str(job.get("id_icims") or job.get("id"))
            title = job.get("title", "")
            
            city = job.get("city")
            state = job.get("state")
            country = job.get("country_code")
            parts = [p for p in [city, state, country] if p]
            location = ", ".join(parts) if parts else job.get("normalized_location") or job.get("location")
            
            is_remote = False
            if location:
                loc_lower = location.lower()
                if any(k in loc_lower for k in ["remote", "telecommute", "anywhere"]):
                    is_remote = True
            if "remote" in title.lower():
                is_remote = True
                
            department = job.get("job_category") or job.get("business_category")
            
            job_path = job.get("job_path")
            apply_url = f"https://www.amazon.jobs{job_path}" if job_path else source_url
            
            desc_parts = []
            if job.get("description"):
                desc_parts.append(job.get("description"))
            if job.get("basic_qualifications"):
                desc_parts.append("### Basic Qualifications\n" + job.get("basic_qualifications"))
            if job.get("preferred_qualifications"):
                desc_parts.append("### Preferred Qualifications\n" + job.get("preferred_qualifications"))
                
            desc_text = clean_html("\n\n".join(desc_parts))
            
            listings.append(JobListing(
                job_id=job_id,
                title=title,
                company="Amazon",
                location=location,
                department=department,
                remote=is_remote,
                employment_type=job.get("job_schedule_type"),
                posted_at=job.get("posted_date"),
                apply_url=apply_url,
                description_text=desc_text,
                source_url=source_url,
                extraction_method="fast-path-api"
            ))
            
        offset += limit
        
    return listings

# ----------------- Main Fast Path Entrypoint -----------------

def scrape_fast_path(url: str, location_filter: Optional[str] = "india") -> List[JobListing]:
    """
    Attempt fast path extraction using:
    1. Phenom People API (Cisco, Adobe, etc.)
    2. Hidden ATS API (Greenhouse, Lever, Workday, etc.)
    3. Static HTML parsing
    4. schema.org JSON-LD
    5. Embedded JSON
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    
    # 1. First check if the input URL directly identifies an ATS
    ats, token = extract_ats_from_url(url)
    
    # If not directly matched, fetch the page to check for redirects and scan HTML
    html_content = ""
    final_url = url
    
    try:
        r = requests.get(url, headers=headers, timeout=10, allow_redirects=True)
        if r.status_code == 200:
            html_content = r.text
            final_url = r.url
    except Exception:
        if not ats:
            return []

    # Check for Phenom People first
    if html_content and is_phenom_people(html_content, final_url):
        try:
            jobs = parse_phenom_people(final_url, html_content, location_filter=location_filter)
            if jobs:
                return jobs
        except Exception as e:
            pass

    if html_content and not ats:
        soup = BeautifulSoup(html_content, "html.parser")
        # Check if landing page has a direct link to a dedicated job search portal
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            text = a.get_text().strip().lower()
            if any(k in href for k in ["search.jobs.", "/search-jobs", "jobs."]) or "search jobs" in text:
                if href.startswith("http") and href != url:
                    ats_sub, token_sub = extract_ats_from_url(href)
                    if ats_sub:
                        ats, token = ats_sub, token_sub
                        final_url = href
                        break

        if not ats:
            ats, token = detect_ats_from_html(html_content, final_url)

    # 2. If an ATS is detected, fetch via API
    if ats and token:
        try:
            jobs = []
            if ats == "greenhouse":
                jobs = parse_greenhouse(token, final_url)
            elif ats == "lever":
                jobs = parse_lever(token, final_url)
            elif ats == "ashby":
                jobs = parse_ashby(token, final_url)
            elif ats == "workable":
                jobs = parse_workable(token, final_url)
            elif ats == "recruitee":
                jobs = parse_recruitee(token, final_url)
            elif ats == "smartrecruiters":
                jobs = parse_smartrecruiters(token, final_url)
            elif ats == "bamboohr":
                jobs = parse_bamboohr(token, final_url)
            elif ats == "workday":
                jobs = parse_workday(token, final_url)
            elif ats == "phenom_people":
                from adapters.phenom_people import parse_phenom_people
                jobs = parse_phenom_people(token, html_content=html_content or "", location_filter=location_filter)
                
            if jobs:
                return jobs
        except Exception as e:
            # Fall through to other fast path parsing if API call fails
            pass

    # Fetch HTML if we don't have it yet
    if not html_content:
        try:
            r = requests.get(url, headers=headers, timeout=10, allow_redirects=True)
            if r.status_code == 200:
                html_content = r.text
                final_url = r.url
        except Exception:
            return []
            
    soup = BeautifulSoup(html_content, "html.parser")
    
    # 3. Try Static HTML
    jobs = parse_static_html(soup, final_url)
    if jobs:
        return jobs
        
    # 4. Try schema.org JSON-LD
    jobs = parse_schema_org(soup, final_url)
    if jobs:
        return jobs
        
    # 5. Try Embedded JSON
    jobs = parse_embedded_json(html_content, final_url)
    if jobs:
        return jobs
        
    return []
