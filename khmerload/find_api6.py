import requests
import json
import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
}

# Get the JS bundle and find how pagination is used
r = requests.get("https://www.khmerload.com/_next/static/chunks/pages/_app-9193100f532dbba3.js",
                  headers=HEADERS, timeout=30)
js = r.text

# Find pagination usage patterns
print("=== Finding pagination variable construction ===")
# Search for where pagination variables are set
for match in re.finditer(r'pagination["\s:]*\{[^}]+\}', js):
    context = js[max(0, match.start()-50):match.end()+50]
    print(f"  {context}\n")

# Search for offset and limit usage
print("\n=== Finding offset/limit patterns ===")
for match in re.finditer(r'offset["\s:]+\d+|limit["\s:]+\d+', js):
    context = js[max(0, match.start()-80):match.end()+80]
    print(f"  ...{context}...\n")

# Look for how the category page constructs the variables
print("\n=== Category page query construction ===")
# Find the category page component
for match in re.finditer(r'(categorySlug|ArticleListFilter|PaginationInput)', js):
    start = max(0, match.start()-200)
    end = min(len(js), match.end()+200)
    context = js[start:end]
    if 'offset' in context or 'limit' in context or 'page' in context.lower():
        print(f"  ...{context}...\n")
