from dataclasses import dataclass, field
from typing import List, Optional
import datetime

@dataclass
class JobListing:
    job_id: str
    title: str
    company: str
    location: Optional[str] = None
    department: Optional[str] = None
    remote: Optional[bool] = None
    employment_type: Optional[str] = None
    experience_level: Optional[str] = None
    posted_at: Optional[str] = None  # YYYY-MM-DD or ISO timestamp
    apply_url: str = ""
    description_text: Optional[str] = None
    source_url: str = ""
    extracted_at: Optional[str] = None  # ISO timestamp
    extraction_method: Optional[str] = None  # fast-path-api | fast-path-html | playwright-heuristic | etc.

    def to_dict(self) -> dict:
        return {
            "job_id": self.job_id,
            "title": self.title,
            "company": self.company,
            "location": self.location,
            "department": self.department,
            "remote": self.remote,
            "employment_type": self.employment_type,
            "experience_level": self.experience_level,
            "posted_at": self.posted_at,
            "apply_url": self.apply_url,
            "description_text": self.description_text,
            "source_url": self.source_url,
            "extracted_at": self.extracted_at or datetime.datetime.utcnow().isoformat() + "Z",
            "extraction_method": self.extraction_method or "unknown"
        }

class BaseAdapter:
    def __init__(self, company_name: str, direct_url: str = ""):
        self.company_name = company_name
        self.direct_url = direct_url

    def fetch_jobs(self) -> List[JobListing]:
        """Fetch and return all active job listings."""
        raise NotImplementedError("Subclasses must implement fetch_jobs")
