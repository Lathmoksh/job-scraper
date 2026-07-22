import sys, os
sys.path.insert(0, os.getcwd())
from adapters.playwright_fallback import scrape_playwright_fallback

url = "https://jobs.apple.com/en-in/search?location=india-INDC"
jobs = scrape_playwright_fallback(url)

print(f"Direct fallback extracted {len(jobs)} jobs:")
for j in jobs[:10]:
    print(f"TITLE: {j.title} | LOC: {j.location}")
