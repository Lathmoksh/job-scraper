from playwright.sync_api import sync_playwright

url = "https://search.jobs.barclays/search-jobs/India"

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(3000)
    
    # Check for pagination links / load more buttons
    btns = page.query_selector_all("a, button, [role='button']")
    print(f"Total clickable elements on Barclays: {len(btns)}")
    
    next_btns = []
    for b in btns:
        txt = (b.inner_text() or "").strip()
        aria = (b.get_attribute("aria-label") or "").strip()
        cls = (b.get_attribute("class") or "").strip()
        rel = (b.get_attribute("rel") or "").strip()
        href = (b.get_attribute("href") or "").strip()
        
        if any(k in txt.lower() or k in aria.lower() or k in cls.lower() for k in ["next", "more", "page", "load"]):
            next_btns.append((txt, aria, cls, href))
            
    print("\nFound Pagination Candidate Buttons:")
    for txt, aria, cls, href in next_btns[:15]:
        print(f"TXT: '{txt}' | ARIA: '{aria}' | CLS: '{cls}' | HREF: '{href}'")
        print("-" * 50)
        
    browser.close()
