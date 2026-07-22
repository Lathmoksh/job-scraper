import time
from playwright.sync_api import sync_playwright

url = "https://jobs.apple.com/en-in/search?location=india-INDC"

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(3000)
    
    count_el = page.query_selector("h2[id='resultCount']")
    if count_el:
        print(f"Apple officially says: {count_el.inner_text()}")
    else:
        print("Could not find result count h2.")
        
    for i in range(15):
        jobs = page.query_selector_all("tbody[id='accordion'] tr")
        print(f"Page {i+1}: {len(jobs)} jobs in DOM")
        
        next_btn = page.query_selector("li.pagination__next a, a.next-page, [aria-label*='Next']")
        if not next_btn or not next_btn.is_visible():
            print("No next button found.")
            break
            
        print("Clicking next...")
        next_btn.click()
        page.wait_for_timeout(3000)
        
    browser.close()
