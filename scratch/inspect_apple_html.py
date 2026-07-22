from playwright.sync_api import sync_playwright

url = "https://jobs.apple.com/en-in/search?location=india-INDC"

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(3000)
    
    links = page.query_selector_all("a[href*='/details/']")
    print(f"Found {len(links)} links with /details/ in href!")
    for l in links[:5]:
        print("LINK:", l.get_attribute("href"), "| TEXT:", l.inner_text().strip())
        print("PARENT HTML:", l.evaluate("el => el.parentElement.outerHTML")[:200])
        print("-" * 50)
        
    browser.close()
