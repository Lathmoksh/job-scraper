"""
API Client — Network Interception & Cached Replay
===================================================
Handles automatic discovery of hidden job APIs on any career page.

Tier hierarchy (fastest to most expensive):
    Tier 1 — Replay a cached API call (pure HTTP, no browser)
    Tier 2 — Refresh auth headers via browser, then replay cached call
    Tier 3 — Full live browser interception (capture new API endpoint)
    Tier 4 — Extract from rendered page HTML (inline JSON/JSON-LD fallback)
"""

import os
import json
import requests
import urllib.parse
from typing import List, Dict, Any, Optional, Tuple
from playwright.sync_api import sync_playwright

from adapters.base import JobListing
from heuristic_json import parse_heuristic_json
from utils import extract_company_name_from_url


CACHE_FILE = "api_discovery_cache.json"


class JobApiClient:
    """
    Discovers and replays the hidden JSON API that a career website uses
    to load its job listings. Caches discovered endpoints so future scrapes
    are instant (no browser required).
    """

    def __init__(self):
        self.cache = self._load_cache()

    # ── Cache I/O ──────────────────────────────────────────────────────────────

    def _load_cache(self) -> Dict[str, Any]:
        if os.path.exists(CACHE_FILE):
            try:
                with open(CACHE_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    def _save_cache(self):
        try:
            with open(CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(self.cache, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    def _domain(self, url: str) -> str:
        return urllib.parse.urlparse(url).netloc.lower()

    # ── Public Entry Point ─────────────────────────────────────────────────────

    def scrape(self, url: str, force_discovery: bool = True) -> List[JobListing]:
        """
        Try all tiers in order and return jobs as soon as any tier succeeds.

        Args:
            url:             The career page URL to scrape.
            force_discovery: If True, launch the browser when no cache exists.
                             Set to False for a fast cache-only check.
        """
        domain = self._domain(url)
        cached = self.cache.get(domain)

        # Tier 1: instant HTTP replay using cached endpoint
        if cached:
            print(f"[*] API Discovery [Tier 1]: Replaying cached endpoint for {domain}...")
            try:
                jobs = self._replay_api(cached, url)
                if jobs:
                    print(f"[+] Tier 1 success — {len(jobs)} jobs from cache.")
                    return jobs
            except Exception as e:
                print(f"[-] Tier 1 failed ({e}), trying session refresh...")

        # Tier 2: refresh expired auth cookies/tokens, then retry the cached call
        if cached:
            print(f"[*] API Discovery [Tier 2]: Refreshing auth session for {domain}...")
            try:
                fresh_headers = self._refresh_session_headers(url)
                if fresh_headers:
                    cached["headers"].update(fresh_headers)
                    self.cache[domain] = cached
                    self._save_cache()

                    jobs = self._replay_api(cached, url)
                    if jobs:
                        print(f"[+] Tier 2 success — {len(jobs)} jobs after session refresh.")
                        return jobs
            except Exception as e:
                print(f"[-] Tier 2 failed: {e}")

        # Tier 3/4: full live browser interception
        if not force_discovery:
            return []

        print(f"[*] API Discovery [Tier 3]: Launching browser to intercept network calls...")
        try:
            location = getattr(self, "_location_filter", "india")
            jobs, new_cached = self._live_intercept(url, location_filter=location)
            if jobs:
                if new_cached:
                    self.cache[domain] = new_cached
                    self._save_cache()
                    print(f"[+] Tier 3 success — captured new API endpoint, {len(jobs)} jobs.")
                else:
                    print(f"[+] Tier 4 success — extracted {len(jobs)} jobs from page HTML.")
                return jobs
        except Exception as e:
            print(f"[-] Live interception failed: {e}")

        return []

    # ── Tier 1: Cached Replay ──────────────────────────────────────────────────

    def _replay_api(self, cached: Dict[str, Any], source_url: str) -> List[JobListing]:
        """Re-issue the cached HTTP request and parse the response."""
        method  = cached.get("method", "GET").upper()
        api_url = cached.get("url")
        headers = cached.get("headers", {})
        payload = cached.get("payload")

        # Strip headers that are specific to the original connection
        headers = {
            k: v for k, v in headers.items()
            if k.lower() not in ["content-length", "accept-encoding", "host"]
        }
        headers.setdefault(
            "User-Agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )

        if method == "POST":
            is_json_payload = "application/json" in headers.get("content-type", headers.get("Content-Type", "")).lower()
            if is_json_payload:
                try:
                    body = json.loads(payload) if isinstance(payload, str) else payload
                    response = requests.post(api_url, json=body, headers=headers, timeout=10)
                except Exception:
                    response = requests.post(api_url, data=payload, headers=headers, timeout=10)
            else:
                response = requests.post(api_url, data=payload, headers=headers, timeout=10)
        else:
            response = requests.get(api_url, headers=headers, timeout=10)

        if response.status_code in (401, 403):
            raise Exception(f"HTTP {response.status_code} — cached session expired")
        response.raise_for_status()

        return parse_heuristic_json(response.json(), source_url)

    # ── Tier 2: Session Refresh ────────────────────────────────────────────────

    def _refresh_session_headers(self, target_url: str) -> Optional[Dict[str, str]]:
        """
        Visit the page in a headless browser just long enough to capture fresh
        cookies and CSRF tokens, then return them without doing a full scrape.
        """
        fresh = {}
        target_domain = urllib.parse.urlparse(target_url).netloc

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ).new_page()

            def capture_auth_headers(request):
                if urllib.parse.urlparse(request.url).netloc == target_domain:
                    for key in ["cookie", "authorization", "x-xsrf-token", "csrf-token"]:
                        val = request.headers.get(key)
                        if val:
                            fresh[key] = val

            page.on("request", capture_auth_headers)
            page.goto(target_url, wait_until="load", timeout=30000)
            page.wait_for_timeout(3000)
            browser.close()

        return fresh or None

    # ── Tier 3: Live Browser Interception ─────────────────────────────────────

    def _live_intercept(
        self, target_url: str, location_filter: str = "india"
    ) -> Tuple[List[JobListing], Optional[Dict[str, Any]]]:
        """
        Open the page in a headless browser, intercept all XHR/fetch responses,
        and look for a JSON payload that looks like a jobs list.

        Also attempts to trigger the search by:
          1. Typing in visible search/location input fields.
          2. Clicking visible 'Search' / 'Find' buttons.
          3. Falling back to inline embedded JSON in the page source.
        """
        captured_endpoint: Dict[str, Any] = {}
        found_jobs: List[JobListing] = []

        search_term = location_filter if location_filter.lower() != "all" else "software engineer"

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ).new_page()

            # ── Network response handler ─────────────────────────────────────
            def on_response(response):
                try:
                    req = response.request
                    # Filter out static media assets
                    if req.resource_type in ["image", "stylesheet", "font", "media"]:
                        return
                    if response.status != 200:
                        return
                    if "json" not in response.headers.get("content-type", "").lower():
                        return

                    data = response.json()
                    jobs = parse_heuristic_json(data, target_url)
                    print(f"    [Interceptor] {req.url} → {len(jobs) if jobs else 0} jobs")

                    if jobs and len(jobs) >= 2 and not found_jobs:
                        print(f"    [Interceptor] ✓ Found job API: {req.url}")
                        captured_endpoint.update({
                            "url":     req.url,
                            "method":  req.method,
                            "headers": dict(req.headers),
                            "payload": req.post_data,
                        })
                        found_jobs.extend(jobs)
                except Exception:
                    pass

            page.on("response", on_response)
            page.goto(target_url, wait_until="load", timeout=30000)
            page.wait_for_timeout(3000)

            # ── Dismiss cookie/consent dialogs ───────────────────────────────
            consent_selectors = [
                "button[id*='accept' i]", "button[class*='accept' i]",
                "button[class*='agree' i]", "button[aria-label*='accept' i]",
                "button[aria-label*='agree' i]", "button[data-action*='accept' i]",
                "[data-consent*='accept' i]", ".consent-modal button",
                "#cookie-accept", "#accept-cookies",
            ]
            for sel in consent_selectors:
                try:
                    btn = page.query_selector(sel)
                    if btn and btn.is_visible():
                        btn.click(force=True)
                        page.wait_for_timeout(1000)
                        print(f"    [Discovery] Dismissed consent dialog: {sel}")
                        break
                except Exception:
                    pass

            # ── Try typing in search inputs to trigger API calls ─────────────
            inputs = page.query_selector_all(
                "input:not([type='hidden']):not([type='checkbox']):not([type='radio']):not([type='submit']):not([type='button']):not([type='file'])"
            )
            if inputs and search_term:
                print(f"    [Discovery] Found {len(inputs)} search input(s).")
                # Prioritize inputs that look like location fields
                target_inp = None
                for inp in inputs:
                    if not inp.is_visible():
                        continue
                    label = (
                        inp.get_attribute("placeholder") or inp.get_attribute("id") or inp.get_attribute("name") or ""
                    ).lower()
                    if any(k in label for k in ["location", "city", "state", "zip", "where", "country"]):
                        target_inp = inp
                        break
                
                # Fallback to first visible input if no location-specific input found
                if not target_inp:
                    for inp in inputs:
                        if inp.is_visible():
                            target_inp = inp
                            break

                if target_inp:
                    try:
                        label = (
                            target_inp.get_attribute("placeholder") or target_inp.get_attribute("id") or target_inp.get_attribute("name") or "unnamed"
                        )
                        print(f"    [Discovery] Typing '{search_term}' into location input '{label}'...")
                        target_inp.click(force=True)
                        target_inp.fill(search_term)
                        target_inp.press("Enter")
                        page.wait_for_timeout(4000)
                    except Exception as e:
                        print(f"    [Discovery] Input error: {e}")

            # ── Try clicking search/submit buttons ────────────────────────────
            if not found_jobs:
                buttons = page.query_selector_all(
                    "form button, input[type='submit'], "
                    "button[type='submit'], button[aria-label*='search' i], "
                    "button[class*='search' i], button[id*='search' i]"
                )
                print(f"    [Discovery] Found {len(buttons)} targeted search button(s).")

                for btn in buttons:
                    try:
                        if not btn.is_visible():
                            continue
                        text = page.evaluate("el => (el.innerText || el.ariaLabel || '').toLowerCase().trim()", btn)
                        if any(bad in text for bad in ["clear", "reset", "remove", "cancel"]):
                            continue
                        print(f"    [Discovery] Clicking search button: '{text}'...")
                        btn.click(force=True)
                        page.wait_for_timeout(3000)
                        if found_jobs:
                            print("    [Discovery] ✓ API triggered via search button click!")
                            break
                    except Exception as e:
                        print(f"    [Discovery] Button click error: {e}")

            # ── Fallback: extract inline JSON embedded in the page source ─────
            if not found_jobs:
                try:
                    from adapters.fast_path import parse_embedded_json
                    html = page.content()
                    embedded = parse_embedded_json(html, target_url)
                    if embedded:
                        print(f"    [Discovery] Extracted {len(embedded)} jobs from page source.")
                        found_jobs.extend(embedded)
                except Exception as e:
                    print(f"    [Discovery] Inline extraction error: {e}")

            browser.close()

        # Deduplicate by title + URL
        seen = set()
        unique_jobs = []
        for job in found_jobs:
            key = f"{job.title}::{job.apply_url}"
            if key not in seen:
                seen.add(key)
                unique_jobs.append(job)

        return unique_jobs, (captured_endpoint or None)
