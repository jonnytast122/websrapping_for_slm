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

# Page 1: offset=0, limit=10
print("=== offset=0, limit=10, social ===")
r = requests.post(GQL, headers=HEADERS, json={
    "query": query,
    "variables": {
        "pagination": {"offset": 0, "limit": 10},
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
        print(f"  {a['id']} - {a['title'][:70]}")

# Page 2: offset=10, limit=10
print("\n=== offset=10, limit=10, social ===")
r = requests.post(GQL, headers=HEADERS, json={
    "query": query,
    "variables": {
        "pagination": {"offset": 10, "limit": 10},
        "filter": {"categorySlug": "social", "siteId": 1}
    }
}, timeout=15)
data = r.json()
if "data" in data:
    articles = data["data"]["articleList"]["listData"]
    print(f"Got {len(articles)} articles")
    for a in articles:
        print(f"  {a['id']} - {a['title'][:70]}")

# Big batch: limit=100
print("\n=== offset=0, limit=100, social ===")
r = requests.post(GQL, headers=HEADERS, json={
    "query": query,
    "variables": {
        "pagination": {"offset": 0, "limit": 100},
        "filter": {"categorySlug": "social", "siteId": 1}
    }
}, timeout=15)
data = r.json()
if "data" in data:
    articles = data["data"]["articleList"]["listData"]
    print(f"Got {len(articles)} articles with limit=100")
    print(f"  First: {articles[0]['id']} - {articles[0]['title'][:50]}")
    print(f"  Last:  {articles[-1]['id']} - {articles[-1]['title'][:50]}")

# Test getting article content directly via GraphQL
print("\n=== Single article with content ===")
art_query = """
query Article($id: Int!, $siteId: Int!) {
  article(id: $id, siteId: $siteId) {
    id
    title
    content
    category { slug name { local } }
    author { nameDisplay }
    publishedDateTime { displayDate { local } }
  }
}
"""
r = requests.post(GQL, headers=HEADERS, json={
    "query": art_query,
    "variables": {"id": 210371, "siteId": 1}
}, timeout=15)
data = r.json()
if "data" in data:
    a = data["data"]["article"]
    print(f"Title: {a['title'][:80]}")
    print(f"Content length: {len(a.get('content', ''))}")
