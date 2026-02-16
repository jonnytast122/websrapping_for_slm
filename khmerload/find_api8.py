import requests, json, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

GQL = "https://graph-public.khmerload.com"
H = {"Content-Type": "application/json", "Origin": "https://www.khmerload.com",
     "User-Agent": "Mozilla/5.0"}

# Test if list query can return content field (to avoid per-article fetches)
q = """query ArticleListInfinite($pagination: PaginationInput!, $filter: ArticleListFilter!) {
  articleList(pagination: $pagination, filter: $filter) {
    listData { id title content category { slug name { local } } author { nameDisplay }
      publishedDateTime { displayDate { local } } }
    pagination { offset limit total }
  }
}"""

r = requests.post(GQL, headers=H, json={"query": q, "variables": {
    "pagination": {"offset": 1, "limit": 2},
    "filter": {"categorySlug": "social", "siteId": 1}
}}, timeout=15)
data = r.json()
if "errors" in data:
    print(f"With content: ERRORS - {data['errors'][0]['message']}")
else:
    articles = data["data"]["articleList"]["listData"]
    for a in articles:
        print(f"ID: {a['id']}, Title: {a['title'][:50]}")
        content = a.get("content", "")
        if content:
            cj = json.loads(content)
            blocks = cj.get("blocks", [])
            print(f"  Content blocks: {len(blocks)}, first: {blocks[0]['data'].get('text','')[:60]}...")
        else:
            print(f"  Content: EMPTY/NULL")

# Also test bigger limit
print("\n=== Testing limit=100 ===")
r = requests.post(GQL, headers=H, json={"query": q, "variables": {
    "pagination": {"offset": 1, "limit": 100},
    "filter": {"categorySlug": "social", "siteId": 1}
}}, timeout=30)
data = r.json()
if "errors" in data:
    print(f"ERRORS: {data['errors'][0]['message']}")
else:
    al = data["data"]["articleList"]
    print(f"Got {len(al['listData'])} articles, total: {al['pagination']['total']}")
    print(f"First has content: {bool(al['listData'][0].get('content'))}")

# Test all categories totals
print("\n=== Category totals ===")
q_count = """query ArticleListInfinite($pagination: PaginationInput!, $filter: ArticleListFilter!) {
  articleList(pagination: $pagination, filter: $filter) {
    pagination { total }
  }
}"""
for cat in ["social","celebrity-entertainment","technology","knowledge","sports","novels","vehicle","business"]:
    r = requests.post(GQL, headers=H, json={"query": q_count, "variables": {
        "pagination": {"offset": 1, "limit": 1},
        "filter": {"categorySlug": cat, "siteId": 1}
    }}, timeout=15)
    data = r.json()
    if "data" in data and data["data"].get("articleList"):
        total = data["data"]["articleList"]["pagination"]["total"]
        print(f"  {cat}: {total:,} articles")
    else:
        print(f"  {cat}: ERROR - {data.get('errors', 'unknown')}")
