from playwright.sync_api import sync_playwright
import json

url = "https://search.jobs.barclays/search-jobs/India"

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page()
    
    def handle_request(req):
        if "widgets" in req.url or "search" in req.url or "jobs" in req.url:
            if req.method == "POST":
                print("\n[POST REQUEST TO]:", req.url)
                print("[PAYLOAD]:", req.post_data)

    page.on("request", handle_request)
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(4000)
    browser.close()
