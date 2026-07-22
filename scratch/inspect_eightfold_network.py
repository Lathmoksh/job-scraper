from playwright.sync_api import sync_playwright

url = "https://aexp.eightfold.ai/careers"

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page()
    
    def handle_response(resp):
        if "json" in resp.headers.get("content-type", ""):
            print("\n[JSON RESP]:", resp.url)
            try:
                data = resp.json()
                if isinstance(data, dict):
                    print("  KEYS:", list(data.keys())[:10])
            except Exception:
                pass

    page.on("response", handle_response)
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(4000)
    browser.close()
