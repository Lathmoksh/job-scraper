import sqlite3
import hashlib
import datetime
from typing import List, Dict, Tuple, Optional
from adapters.base import JobListing
from utils import normalize_text

class JobTracker:
    def __init__(self, db_path: str = "jobs_tracker.db"):
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    hash_key TEXT PRIMARY KEY,
                    job_id TEXT,
                    company TEXT,
                    title TEXT,
                    location TEXT,
                    remote INTEGER,
                    department TEXT,
                    employment_type TEXT,
                    experience_level TEXT,
                    posted_at TEXT,
                    apply_url TEXT,
                    description_text TEXT,
                    source_url TEXT,
                    extracted_at TEXT,
                    extraction_method TEXT,
                    first_seen TEXT,
                    last_seen TEXT,
                    is_active INTEGER,
                    content_hash TEXT
                )
            """)
            conn.commit()

    def _generate_hash_key(self, company: str, title: str, location: Optional[str]) -> str:
        """
        Generate 16-character deduplication hash as per solution.md.
        Composite Key: SHA256(company.lower() + "::" + title.lower() + "::" + (location or "").lower())[:16]
        """
        comp = company.lower().strip()
        tit = title.lower().strip()
        loc = (location or "").lower().strip()
        combined = f"{comp}::{tit}::{loc}"
        return hashlib.sha256(combined.encode("utf-8")).hexdigest()[:16]

    def _generate_content_hash(self, listing: JobListing) -> str:
        """Generate content hash to detect changes in details."""
        dept = listing.department or ""
        emp_type = listing.employment_type or ""
        exp_lvl = listing.experience_level or ""
        desc_text = listing.description_text or ""
        apply_url = listing.apply_url or ""
        posted = listing.posted_at or ""
        
        combined = f"{listing.title}|{listing.location}|{dept}|{emp_type}|{exp_lvl}|{desc_text}|{apply_url}|{posted}"
        return hashlib.sha256(combined.encode("utf-8")).hexdigest()

    def process_listings(self, listings: List[JobListing], company_name: str) -> Dict[str, List[JobListing]]:
        """
        Deduplicates, identifies new/updated/closed jobs, and persists state in SQLite.
        Returns a dict of listings grouped by change type: 'new', 'updated', 'closed', 'unchanged'.
        """
        now_str = datetime.datetime.now(datetime.timezone.utc).isoformat() + "Z"
        
        results = {
            "new": [],
            "updated": [],
            "closed": [],
            "unchanged": []
        }
        
        current_hashes = set()
        
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            for listing in listings:
                hash_key = self._generate_hash_key(listing.company, listing.title, listing.location)
                current_hashes.add(hash_key)
                
                content_hash = self._generate_content_hash(listing)
                
                # Check database for existing record
                cursor.execute("SELECT * FROM jobs WHERE hash_key = ?", (hash_key,))
                row = cursor.fetchone()
                
                if row is None:
                    # New Job
                    listing.extracted_at = now_str
                    
                    cursor.execute("""
                        INSERT INTO jobs (
                            hash_key, job_id, company, title, location, remote, department,
                            employment_type, experience_level, posted_at, apply_url,
                            description_text, source_url, extracted_at, extraction_method,
                            first_seen, last_seen, is_active, content_hash
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """, (
                        hash_key, listing.job_id, listing.company, listing.title,
                        listing.location, 1 if listing.remote else 0, listing.department,
                        listing.employment_type, listing.experience_level, listing.posted_at,
                        listing.apply_url, listing.description_text, listing.source_url,
                        listing.extracted_at, listing.extraction_method,
                        now_str, now_str, content_hash
                    ))
                    
                    results["new"].append(listing)
                else:
                    # Existing Job
                    db_content_hash = row["content_hash"]
                    was_active = bool(row["is_active"])
                    
                    listing.extracted_at = now_str
                    
                    if content_hash != db_content_hash or not was_active:
                        # Job is updated (or reactivated)
                        cursor.execute("""
                            UPDATE jobs SET
                                job_id = ?, title = ?, location = ?, remote = ?, department = ?,
                                employment_type = ?, experience_level = ?, posted_at = ?, apply_url = ?,
                                description_text = ?, source_url = ?, extracted_at = ?, extraction_method = ?,
                                last_seen = ?, is_active = 1, content_hash = ?
                            WHERE hash_key = ?
                        """, (
                            listing.job_id, listing.title, listing.location, 1 if listing.remote else 0,
                            listing.department, listing.employment_type, listing.experience_level,
                            listing.posted_at, listing.apply_url, listing.description_text,
                            listing.source_url, listing.extracted_at, listing.extraction_method,
                            now_str, content_hash, hash_key
                        ))
                        results["updated"].append(listing)
                    else:
                        # Unchanged job, just update last_seen and extracted_at
                        cursor.execute("""
                            UPDATE jobs SET 
                                last_seen = ?, 
                                extracted_at = ?, 
                                is_active = 1 
                            WHERE hash_key = ?
                        """, (now_str, now_str, hash_key))
                        results["unchanged"].append(listing)
            
            # Find closed jobs (jobs that were active for this company but not found in the current run)
            # Find the company identifier pattern
            cursor.execute("""
                SELECT * FROM jobs 
                WHERE LOWER(company) = ? AND is_active = 1
            """, (company_name.lower(),))
            
            active_rows = cursor.fetchall()
            for row in active_rows:
                db_hash_key = row["hash_key"]
                if db_hash_key not in current_hashes:
                    # Mark job as closed
                    cursor.execute("UPDATE jobs SET is_active = 0, last_seen = ? WHERE hash_key = ?", (now_str, db_hash_key))
                    
                    # Convert row to JobListing object
                    closed_listing = JobListing(
                        job_id=row["job_id"],
                        title=row["title"],
                        company=row["company"],
                        department=row["department"],
                        location=row["location"],
                        remote=bool(row["remote"]),
                        employment_type=row["employment_type"],
                        experience_level=row["experience_level"],
                        posted_at=row["posted_at"],
                        apply_url=row["apply_url"],
                        description_text=row["description_text"],
                        source_url=row["source_url"],
                        extracted_at=now_str,
                        extraction_method=row["extraction_method"]
                    )
                    results["closed"].append(closed_listing)
                    
            conn.commit()
            
        return results

    def get_active_listings(self, company_name: str) -> List[JobListing]:
        """Fetch all active listings for a company from database."""
        listings = []
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM jobs 
                WHERE LOWER(company) = ? AND is_active = 1
            """, (company_name.lower(),))
            rows = cursor.fetchall()
            for row in rows:
                listings.append(JobListing(
                    job_id=row["job_id"],
                    title=row["title"],
                    company=row["company"],
                    department=row["department"],
                    location=row["location"],
                    remote=bool(row["remote"]),
                    employment_type=row["employment_type"],
                    experience_level=row["experience_level"],
                    posted_at=row["posted_at"],
                    apply_url=row["apply_url"],
                    description_text=row["description_text"],
                    source_url=row["source_url"],
                    extracted_at=row["extracted_at"],
                    extraction_method=row["extraction_method"]
                ))
        return listings
