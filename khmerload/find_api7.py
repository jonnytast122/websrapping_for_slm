import requests
import json
import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

GQL = "https://graph-public.khmerload.com"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Content-Type": "application/json",
    "Origin": "https://www.khmerload.com",
    "Referer": "https://www.khmerload.com/",
}

# The full query from the JS bundle with pagination in response
query = """
query ArticleListInfinite($pagination: PaginationInput!, $filter: ArticleListFilter!) {
  articleList(pagination: $pagination, filter: $filter) {
    listData {
      id
      title
      summary
      category { slug name { local } }
      author { id nameDisplay }
      publishedDateTime { displayDate { local } }
    }
    pagination {
      offset
      limit
      total
    }
  }
}
"""

# Try different pagination formats
tests = [
    {"offset": 1, "limit": 10},
    {"offset": 10, "limit": 10},
    {"offset": 0, "limit": 10},
]

for pag in tests:
    print(f"\n=== pagination: {pag} ===")
    payload = {
        "query": query,
        "variables": {
            "pagination": pag,
            "filter": {"categorySlug": "social", "siteId": 1}
        }
    }
    # Print actual JSON being sent
    print(f"  Payload: {json.dumps(payload['variables'])}")
    try:
        r = requests.post(GQL, headers=HEADERS, json=payload, timeout=15)
        data = r.json()
        if "errors" in data:
            print(f"  Errors: {data['errors'][0]['message']}")
        if "data" in data and data["data"] and data["data"].get("articleList"):
            al = data["data"]["articleList"]
            pag_resp = al.get("pagination", {})
            articles = al.get("listData", [])
            print(f"  Pagination: {pag_resp}")
            print(f"  Articles: {len(articles)}")
            if articles:
                print(f"    First: {articles[0]['id']} - {articles[0]['title'][:50]}")
                print(f"    Last: {articles[-1]['id']} - {articles[-1]['title'][:50]}")
    except Exception as e:
        print(f"  Exception: {e}")

# Also try raw HTTP to see exact response
print("\n\n=== Raw request debug ===")
import urllib.request
req_data = json.dumps({
    "query": query,
    "variables": {
        "pagination": {"offset": 0, "limit": 10},
        "filter": {"categorySlug": "social", "siteId": 1}
    }
}).encode()
req = urllib.request.Request(GQL, data=req_data, headers={
    "Content-Type": "application/json",
    "User-Agent": "Mozilla/5.0",
    "Origin": "https://www.khmerload.com",
})
try:
    with urllib.request.urlopen(req, timeout=15) as resp:
        body = resp.read().decode()
        print(f"  Status: {resp.status}")
        print(f"  Body: {body[:500]}")
except Exception as e:
    print(f"  Error: {e}")
    if hasattr(e, 'read'):
        print(f"  Response: {e.read().decode()[:500]}")
