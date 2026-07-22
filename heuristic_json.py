import re
import urllib.parse
from typing import List, Dict, Any, Tuple, Optional
from adapters.base import JobListing
from utils import clean_html, extract_company_name_from_url

# Heuristic keyword matchers for job object fields
FIELD_KEYWORDS = {
    "title": ["title", "name", "position", "jobtitle", "job_title", "role", "headline", "req_title"],
    "company": ["company", "company_name", "employer", "brand", "organization", "client"],
    "location": ["location", "city", "country", "state", "normalized_location", "office", "workplace", "locations"],
    "description": ["description", "summary", "details", "job_description", "content", "body", "description_text"],
    "apply_url": ["url", "link", "apply", "href", "applyurl", "apply_url", "job_path", "jobpath", "job_url"],
    "id": ["id", "uuid", "jobid", "reqid", "requisition_id", "job_id", "req_id", "guid"],
    "posted_at": ["date", "posted", "published", "dateposted", "posted_date", "created", "updated", "postedat"],
    "department": ["department", "category", "team", "business_category", "job_category", "department_name"],
    "employment_type": ["employmenttype", "employment_type", "type", "schedule", "job_schedule_type", "job_type"],
}

def find_arrays(data: Any, path: str = "") -> List[Tuple[str, List[Any]]]:
    """Recursively search a JSON structure for lists/arrays of objects."""
    results = []
    if isinstance(data, list):
        # We only care about lists of dictionaries (objects)
        if data and all(isinstance(x, dict) for x in data):
            results.append((path or "root", data))
        for idx, item in enumerate(data):
            results.extend(find_arrays(item, f"{path}[{idx}]"))
    elif isinstance(data, dict):
        for k, v in data.items():
            sub_path = f"{path}.{k}" if path else k
            results.extend(find_arrays(v, sub_path))
    return results

def score_field_key(key: str, field: str) -> float:
    """Score a key string against a field's keywords based on matches."""
    key_lower = key.lower()
    
    # Exclude image/thumbnail/logo keys when matching apply_url
    if field == "apply_url":
        if any(img_k in key_lower for img_k in ["thumb", "image", "img", "logo", "icon", "media", "avatar"]):
            return 0.0

    score = 0.0
    for kw in FIELD_KEYWORDS[field]:
        if kw == key_lower:
            score += 1.0  # Exact match
        elif kw in key_lower:
            score += 0.5  # Substring match
    return score

def analyze_job_array(arr: List[Dict[str, Any]]) -> Tuple[float, Dict[str, str]]:
    """
    Score an array of objects to see if it represents a list of job postings.
    Returns (average_confidence_score, field_mappings).
    """
    if not arr:
        return 0.0, {}

    # Sample up to 5 items to determine mappings
    sample_size = min(5, len(arr))
    samples = arr[:sample_size]

    # Initialize score maps for keys present in the objects
    key_scores: Dict[str, Dict[str, float]] = {}
    
    # Analyze keys of samples
    for item in samples:
        for k, v in item.items():
            if k not in key_scores:
                key_scores[k] = {field: 0.0 for field in FIELD_KEYWORDS}
            
            # Type-based filtering and grading
            v_str = str(v) if v is not None else ""
            
            for field in FIELD_KEYWORDS:
                base_score = score_field_key(k, field)
                if base_score == 0:
                    continue
                
                # Apply rules/constraints to reduce false matches
                if field == "title":
                    if isinstance(v, str) and 3 < len(v_str) < 150:
                        key_scores[k][field] += base_score
                elif field == "description":
                    if isinstance(v, str) and len(v_str) > 100:
                        key_scores[k][field] += base_score + 1.0
                elif field == "apply_url":
                    # Check if it is a URL or a relative path
                    if isinstance(v, str) and (v_str.startswith("http") or v_str.startswith("/") or ".com" in v_str):
                        key_scores[k][field] += base_score + 1.0
                elif field == "location":
                    if isinstance(v, (str, dict, list)):
                        key_scores[k][field] += base_score
                else:
                    key_scores[k][field] += base_score

    # Determine best key mapping for each field
    best_mappings = {}
    total_score = 0.0
    
    for field in FIELD_KEYWORDS:
        best_key = None
        max_score = 0.0
        for k, scores in key_scores.items():
            avg_score = scores[field] / sample_size
            if avg_score > max_score:
                max_score = avg_score
                best_key = k
                
        # Require a threshold of confidence for vital fields
        if best_key and max_score >= 0.3:
            best_mappings[field] = best_key
            if field in ["title", "apply_url", "id"]:
                total_score += max_score

    # We must have title, and at least one of (apply_url or id), plus description or location
    if "title" not in best_mappings:
        return 0.0, {}
    if "apply_url" not in best_mappings and "id" not in best_mappings:
        return 0.0, {}
    if "description" not in best_mappings and "location" not in best_mappings:
        return 0.0, {}

    return total_score, best_mappings

def extract_field_value(item: Dict[str, Any], key: str) -> str:
    """Extract and stringify value from dictionary item, resolving sub-objects."""
    val = item.get(key)
    if val is None:
        return ""
    if isinstance(val, dict):
        # Resolve common location/address objects
        parts = []
        for sub_k in ["name", "label", "text", "city", "state", "country", "country_code"]:
            if sub_k in val and val[sub_k]:
                parts.append(str(val[sub_k]))
        if parts:
            return ", ".join(parts)
        # Fallback to joining all string values
        return ", ".join(str(v) for v in val.values() if isinstance(v, (str, int, float)))
    if isinstance(val, list):
        return ", ".join(str(v) for v in val)
    return str(val).strip()

def parse_heuristic_json(data: Dict[str, Any], source_url: str) -> List[JobListing]:
    """Find the best matching jobs array in the JSON and extract JobListing objects."""
    arrays = find_arrays(data)
    if not arrays:
        return []

    best_path = None
    best_arr = None
    best_score = 0.0
    best_mappings = {}

    for path, arr in arrays:
        score, mappings = analyze_job_array(arr)
        if score > best_score:
            best_score = score
            best_path = path
            best_arr = arr
            best_mappings = mappings

    # Require a baseline confidence score
    if not best_arr or best_score < 0.8:
        return []

    listings = []
    company_name = extract_company_name_from_url(source_url)

    for idx, item in enumerate(best_arr):
        title = extract_field_value(item, best_mappings["title"])
        if not title or len(title) < 3:
            continue

        apply_url = ""
        if "apply_url" in best_mappings:
            apply_url = extract_field_value(item, best_mappings["apply_url"])
            # Ignore image URLs accidentally mapped as apply_url
            if any(apply_url.lower().endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp"]):
                apply_url = ""
            elif apply_url and not apply_url.startswith("http"):
                apply_url = urllib.parse.urljoin(source_url, apply_url)
                
        # If no explicit URL, construct it dynamically using the ID and the base URL
        if not apply_url and "id" in best_mappings:
            job_id = extract_field_value(item, best_mappings["id"])
            if job_id:
                base = source_url.split('?')[0].rstrip('/')
                apply_url = f"{base}/job/{job_id}/"

        # Skip void or utility actions
        if not apply_url or apply_url.startswith("javascript:") or apply_url.strip() == "#":
            continue

        # Real job detail URLs usually have a deeper path than just root /country/lang
        parsed_apply = urllib.parse.urlparse(apply_url)
        path_lower = parsed_apply.path.lower()
        if not any(k in path_lower for k in ["/job/", "/jobs/", "/apply/", "/posting/", "/details/", "/careers/"]):
            # Check if path contains a numeric pattern or req ID like /12345/
            if not re.search(r'/\d+', path_lower) and not re.search(r'/[rR]\d+', path_lower):
                continue

        location = extract_field_value(item, best_mappings["location"]) if "location" in best_mappings else None
        
        # Check for remote status
        is_remote = False
        if location:
            loc_lower = location.lower()
            if any(k in loc_lower for k in ["remote", "anywhere", "telecommute", "virtual"]):
                is_remote = True
        if "remote" in title.lower():
            is_remote = True

        desc_raw = extract_field_value(item, best_mappings["description"]) if "description" in best_mappings else ""
        desc_text = clean_html(desc_raw) if desc_raw else title

        job_id = item.get("id") or item.get("jobId") or item.get("id_icims") or item.get("reqId")
        if job_id:
            job_id = str(job_id)
        else:
            # Fallback to title/location hash
            import hashlib
            job_id = hashlib.sha256(f"{title}_{location or idx}".encode()).hexdigest()[:12]

        listings.append(JobListing(
            job_id=job_id,
            title=title,
            company=extract_field_value(item, best_mappings["company"]) if "company" in best_mappings else company_name,
            location=location,
            department=extract_field_value(item, best_mappings["department"]) if "department" in best_mappings else None,
            remote=is_remote,
            employment_type=extract_field_value(item, best_mappings["employment_type"]) if "employment_type" in best_mappings else None,
            posted_at=extract_field_value(item, best_mappings["posted_at"]) if "posted_at" in best_mappings else None,
            apply_url=apply_url,
            description_text=desc_text,
            source_url=source_url,
            extraction_method="discovered-api"
        ))

    return listings
