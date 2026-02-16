import requests
import json
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

GQL = "https://graph-public.khmerload.com"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Content-Type": "application/json",
    "Origin": "https://www.khmerload.com",
    "Referer": "https://www.khmerload.com/",
}

# Test list query without pagination response fields (match the original query)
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
  }
}
"""

# Test page 1
print("=== Page 1, social ===")
r = requests.post(GQL, headers=HEADERS, json={
    "query": query,
    "variables": {
        "pagination": {"page": 1, "size": 10},
        "filter": {"categorySlug": "social", "siteId": 1}
    }
}, timeout=15)
data = r.json()
if "errors" in data:
    print(f"Errors: {json.dumps(data['errors'], indent=2)[:500]}")
if "data" in data:
    articles = data["data"]["articleList"]["listData"]
    print(f"Got {len(articles)} articles")
    for a in articles:
        print(f"  {a['id']} - {a['title'][:60]}")

# Test page 2
print("\n=== Page 2, social ===")
r = requests.post(GQL, headers=HEADERS, json={
    "query": query,
    "variables": {
        "pagination": {"page": 2, "size": 10},
        "filter": {"categorySlug": "social", "siteId": 1}
    }
}, timeout=15)
data = r.json()
if "data" in data:
    articles = data["data"]["articleList"]["listData"]
    print(f"Got {len(articles)} articles")
    for a in articles:
        print(f"  {a['id']} - {a['title'][:60]}")

# Test page 2038 (last page)
print("\n=== Page 2038, social (last page) ===")
r = requests.post(GQL, headers=HEADERS, json={
    "query": query,
    "variables": {
        "pagination": {"page": 2038, "size": 10},
        "filter": {"categorySlug": "social", "siteId": 1}
    }
}, timeout=15)
data = r.json()
if "data" in data:
    articles = data["data"]["articleList"]["listData"]
    print(f"Got {len(articles)} articles")
    for a in articles[:3]:
        print(f"  {a['id']} - {a['title'][:60]}")

# Test bigger page size
print("\n=== Page 1, size=50, social ===")
r = requests.post(GQL, headers=HEADERS, json={
    "query": query,
    "variables": {
        "pagination": {"page": 1, "size": 50},
        "filter": {"categorySlug": "social", "siteId": 1}
    }
}, timeout=15)
data = r.json()
if "data" in data:
    articles = data["data"]["articleList"]["listData"]
    print(f"Got {len(articles)} articles with size=50")
