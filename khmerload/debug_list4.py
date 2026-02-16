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

# Find exact cutoff for limit=100
print("=== Cutoff for limit=100 ===")
for offset in [200, 210, 220, 230, 240, 245, 249, 250]:
    time.sleep(0.2)
    r = requests.post(GQL, headers=H, json={"query": query, "variables": {
        "pagination": {"offset": offset, "limit": 100},
        "filter": {"categorySlug": "social", "siteId": 1}
    }}, timeout=15)
    count = len(r.json()["data"]["articleList"]["listData"])
    print(f"  offset={offset}, limit=100: {count}")

# Test how far we can go with limit=10
print("\n=== High offsets with limit=10 ===")
for offset in [500, 1000, 5000, 10000, 15000, 20000, 20370]:
    time.sleep(0.2)
    r = requests.post(GQL, headers=H, json={"query": query, "variables": {
        "pagination": {"offset": offset, "limit": 10},
        "filter": {"categorySlug": "social", "siteId": 1}
    }}, timeout=15)
    data = r.json()
    if "errors" in data:
        print(f"  offset={offset}, limit=10: ERROR")
    else:
        al = data["data"]["articleList"]
        count = len(al["listData"]) if al else 0
        print(f"  offset={offset}, limit=10: {count}")

# Test with limit=50
print("\n=== High offsets with limit=50 ===")
for offset in [500, 1000, 5000, 10000, 20000]:
    time.sleep(0.2)
    r = requests.post(GQL, headers=H, json={"query": query, "variables": {
        "pagination": {"offset": offset, "limit": 50},
        "filter": {"categorySlug": "social", "siteId": 1}
    }}, timeout=15)
    data = r.json()
    al = data["data"]["articleList"]
    count = len(al["listData"]) if al else 0
    print(f"  offset={offset}, limit=50: {count}")
