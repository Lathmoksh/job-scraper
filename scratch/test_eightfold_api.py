import requests
import json

url = "https://aexp.eightfold.ai/api/apply/v2/jobs?domain=aexp.com&start=0&num=10"
headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

r = requests.get(url, headers=headers)
print("Eightfold API status:", r.status_code)
if r.status_code == 200:
    data = r.json()
    jobs = data.get("positions", [])
    print(f"Eightfold API returned {len(jobs)} jobs! Total positions: {data.get('total')}")
    for j in jobs[:5]:
        print("TITLE:", j.get("name"), "| LOC:", j.get("location"))
