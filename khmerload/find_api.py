import requests
import json
import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}

# Test common GraphQL endpoints
endpoints = [
    "https://www.khmerload.com/graphql",
    "https://www.khmerload.com/api/graphql",
    "https://www.khmerload.com/api",
    "https://api.khmerload.com/graphql",
    "https://www.khmerload.com/_api/graphql",
]

query = '{"query":"{__typename}"}'

print("=== Testing GraphQL endpoints ===")
for url in endpoints:
    try:
        r = requests.post(url, headers={**HEADERS, "Content-Type": "application/json"},
                         data=query, timeout=10, allow_redirects=False)
        print(f"  {url} -> {r.status_code} | {r.text[:200]}")
    except Exception as e:
        print(f"  {url} -> ERROR: {e}")

# Now look at the JS bundles for the GraphQL endpoint
print("\n=== Searching JS bundles for API URL ===")
r = requests.get("https://www.khmerload.com/category/social", headers=HEADERS, timeout=30)
html = r.text

# Find all JS chunk URLs
js_urls = re.findall(r'src="(/_next/static/[^"]+\.js)"', html)
print(f"Found {len(js_urls)} JS bundles")

# Check first few for graphql/api references
for js_url in js_urls[:10]:
    full_url = f"https://www.khmerload.com{js_url}"
    try:
        jr = requests.get(full_url, headers=HEADERS, timeout=15)
        # Search for GraphQL endpoint patterns
        patterns = re.findall(r'(?:graphql|api|endpoint|httpLink|uri)["\s:=]+["\']?(https?://[^"\'\s,]+|/[a-zA-Z][^"\'\\s,]*graphql[^"\'\\s,]*)', jr.text, re.IGNORECASE)
        if patterns:
            print(f"\n  FOUND in {js_url}:")
            for p in patterns:
                print(f"    {p}")
        # Also look for fetch/axios calls with article queries
        article_patterns = re.findall(r'(fetch|axios|httpLink|createHttpLink|ApolloClient)\(["\']([^"\']+)["\']', jr.text)
        if article_patterns:
            print(f"\n  API calls in {js_url}:")
            for method, url_found in article_patterns:
                print(f"    {method}({url_found})")
    except:
        pass

# Also look for the GraphQL endpoint in inline scripts
print("\n=== Searching inline scripts ===")
for match in re.finditer(r'<script[^>]*>(.*?)</script>', html, re.DOTALL):
    script = match.group(1)
    if any(kw in script.lower() for kw in ['graphql', 'apollo', 'httplink', 'endpoint']):
        # Find URLs in this script
        urls = re.findall(r'https?://[^\s"\'<>]+(?:graphql|api)[^\s"\'<>]*', script)
        if urls:
            print(f"  Found URLs: {urls}")
        # Find relative paths
        paths = re.findall(r'["\']/((?:api|graphql)[^"\']*)["\']', script)
        if paths:
            print(f"  Found paths: {paths}")
