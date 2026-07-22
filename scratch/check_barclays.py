from playwright.sync_api import sync_playwright

url = "https://home.barclays/careers/"

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(2000)
    
    links = page.query_selector_all("a[href]")
    print(f"Total links on Barclays landing page: {len(links)}")
    
    search_links = []
    for l in links:
        href = l.get_attribute("href") or ""
        text = l.inner_text().strip().lower()
        if "search" in href or "search" in text or "jobs" in href or "roles" in text:
            search_links.append((text, href))
            
    print("\nFound Search/Jobs Links:")
    for text, href in search_links[:10]:
        print(f"TEXT: '{text}' | HREF: {href}")
        
    browser.close()
