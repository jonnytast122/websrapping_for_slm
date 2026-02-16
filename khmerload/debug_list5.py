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

# Theory: offset is PAGE NUMBER, not position
# social has 20,378 articles
# With limit=100: total pages = ceil(20378/100) = 204
# Last page (204) should have 78 articles

print("=== Testing offset as PAGE NUMBER (limit=100, social) ===")
for page in [1, 2, 3, 100, 200, 203, 204, 205]:
    time.sleep(0.2)
    r = requests.post(GQL, headers=H, json={"query": query, "variables": {
        "pagination": {"offset": page, "limit": 100},
        "filter": {"categorySlug": "social", "siteId": 1}
    }}, timeout=15)
    data = r.json()
    if "errors" in data:
        print(f"  page {page}: ERROR")
    else:
        al = data["data"]["articleList"]
        count = len(al["listData"]) if al else 0
        ids = [a["id"] for a in al["listData"]] if al and al["listData"] else []
        first = ids[0] if ids else "N/A"
        last = ids[-1] if ids else "N/A"
        print(f"  page {page:>4}: {count:>3} articles, IDs: {first}..{last}")

# Verify pages are consecutive (no overlap)
print("\n=== Verify page 1 and 2 don't overlap ===")
ids_p1, ids_p2 = set(), set()
for page, id_set in [(1, ids_p1), (2, ids_p2)]:
    r = requests.post(GQL, headers=H, json={"query": query, "variables": {
        "pagination": {"offset": page, "limit": 10},
        "filter": {"categorySlug": "social", "siteId": 1}
    }}, timeout=15)
    for a in r.json()["data"]["articleList"]["listData"]:
        id_set.add(a["id"])
print(f"  Page 1 IDs: {sorted(ids_p1, reverse=True)}")
print(f"  Page 2 IDs: {sorted(ids_p2, reverse=True)}")
print(f"  Overlap: {ids_p1 & ids_p2}")

# With limit=10: total pages = ceil(20378/10) = 2038 (matches user's number!)
print("\n=== Testing last pages with limit=10 ===")
for page in [2035, 2036, 2037, 2038, 2039]:
    time.sleep(0.2)
    r = requests.post(GQL, headers=H, json={"query": query, "variables": {
        "pagination": {"offset": page, "limit": 10},
        "filter": {"categorySlug": "social", "siteId": 1}
    }}, timeout=15)
    al = r.json()["data"]["articleList"]
    count = len(al["listData"]) if al else 0
    print(f"  page {page}: {count} articles")
