import requests, json, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

GQL = "https://graph-public.khmerload.com"
H = {"Content-Type": "application/json", "Origin": "https://www.khmerload.com",
     "User-Agent": "Mozilla/5.0"}

query = """
query ArticleListInfinite($pagination: PaginationInput!, $filter: ArticleListFilter!) {
  articleList(pagination: $pagination, filter: $filter) {
    listData { id }
    pagination { offset limit total }
  }
}
"""

# Systematic test: what's the max offset+limit that works?
print("=== Testing offset+limit boundary ===")
for offset, limit in [
    (1, 100), (1, 200), (1, 300), (1, 500),
    (200, 100), (200, 200),
    (250, 10), (250, 50), (250, 100),
    (300, 10), (300, 50),
    (350, 10),
    (1, 1000),
]:
    time.sleep(0.2)
    r = requests.post(GQL, headers=H, json={
        "query": query,
        "variables": {
            "pagination": {"offset": offset, "limit": limit},
            "filter": {"categorySlug": "social", "siteId": 1}
        }
    }, timeout=15)
    data = r.json()
    if "errors" in data:
        print(f"offset={offset:>4}, limit={limit:>4}: ERROR - {data['errors'][0]['message'][:60]}")
    elif data["data"]["articleList"]:
        al = data["data"]["articleList"]
        count = len(al["listData"])
        print(f"offset={offset:>4}, limit={limit:>4}: got {count:>4} articles")
    else:
        print(f"offset={offset:>4}, limit={limit:>4}: NULL")
