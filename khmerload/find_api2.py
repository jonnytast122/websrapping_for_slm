import requests
import json
import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Content-Type": "application/json",
    "Origin": "https://www.khmerload.com",
    "Referer": "https://www.khmerload.com/",
}

GQL_URL = "https://graph-public.khmerload.com"

# Test introspection
print("=== Testing GraphQL introspection ===")
try:
    r = requests.post(GQL_URL, headers=HEADERS, json={
        "query": "{__typename}"
    }, timeout=15)
    print(f"Status: {r.status_code}")
    print(f"Body: {r.text[:500]}")
except Exception as e:
    print(f"Error: {e}")

# Try introspection to find queries
print("\n=== Introspection ===")
try:
    r = requests.post(GQL_URL, headers=HEADERS, json={
        "query": "{ __schema { queryType { fields { name } } } }"
    }, timeout=15)
    print(f"Status: {r.status_code}")
    data = r.json()
    if "data" in data and data["data"].get("__schema"):
        fields = data["data"]["__schema"]["queryType"]["fields"]
        print("Available queries:")
        for f in fields:
            print(f"  - {f['name']}")
    else:
        print(f"Response: {json.dumps(data, indent=2)[:1000]}")
except Exception as e:
    print(f"Error: {e}")

# Now get the JS bundle to extract the exact query
print("\n=== Extracting GraphQL queries from JS bundle ===")
r = requests.get("https://www.khmerload.com/_next/static/chunks/pages/_app-9193100f532dbba3.js",
                  headers={"User-Agent": HEADERS["User-Agent"]}, timeout=30)
js = r.text

# Look for article-related queries
for pattern in [r'articleFrontPage', r'articleCategory', r'articleList', r'articles?(?:\(|Query)',
                r'latestArticle', r'categoryArticle']:
    matches = [(m.start(), m.group()) for m in re.finditer(pattern, js, re.IGNORECASE)]
    if matches:
        print(f"\n  Found '{pattern}' at {len(matches)} locations:")
        for pos, match in matches[:3]:
            context = js[max(0, pos-100):pos+200]
            print(f"    ...{context}...")
