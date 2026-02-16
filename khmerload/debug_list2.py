import requests, json, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

GQL = "https://graph-public.khmerload.com"
H = {"Content-Type": "application/json", "Origin": "https://www.khmerload.com",
     "User-Agent": "Mozilla/5.0"}

query = """
query ArticleListInfinite($pagination: PaginationInput!, $filter: ArticleListFilter!) {
  articleList(pagination: $pagination, filter: $filter) {
    listData { id title }
    pagination { offset limit total }
  }
}
"""

# Find exact cutoff between 200 and 290
print("=== Finding exact offset cutoff (social) ===")
for offset in range(250, 295, 5):
    r = requests.post(GQL, headers=H, json={
        "query": query,
        "variables": {
            "pagination": {"offset": offset, "limit": 100},
            "filter": {"categorySlug": "social", "siteId": 1}
        }
    }, timeout=15)
    data = r.json()
    al = data["data"]["articleList"]
    count = len(al["listData"])
    print(f"offset={offset}: got {count} articles")
    if count == 0:
        break

# Try smaller page sizes with higher offsets
print("\n=== Testing smaller limit at high offsets ===")
for limit in [10, 20, 50]:
    r = requests.post(GQL, headers=H, json={
        "query": query,
        "variables": {
            "pagination": {"offset": 280, "limit": limit},
            "filter": {"categorySlug": "social", "siteId": 1}
        }
    }, timeout=15)
    data = r.json()
    al = data["data"]["articleList"]
    count = len(al["listData"])
    print(f"offset=280, limit={limit}: got {count}")

# Try sort or different filter
print("\n=== Test: get oldest articles with high offsets ===")
# Maybe we need a different approach - filter by date or ID range
query2 = """
query ArticleListInfinite($pagination: PaginationInput!, $filter: ArticleListFilter!) {
  articleList(pagination: $pagination, filter: $filter) {
    listData { id title publishedDateTime { displayDate { local } } }
    pagination { offset limit total }
  }
}
"""

# Check the last article we can get
r = requests.post(GQL, headers=H, json={
    "query": query2,
    "variables": {
        "pagination": {"offset": 270, "limit": 100},
        "filter": {"categorySlug": "social", "siteId": 1}
    }
}, timeout=15)
data = r.json()
al = data["data"]["articleList"]
articles = al["listData"]
if articles:
    print(f"Got {len(articles)} articles at offset 270")
    print(f"  Last article: ID={articles[-1]['id']}, date={articles[-1]['publishedDateTime']['displayDate']['local']}")
    print(f"  First article: ID={articles[0]['id']}, date={articles[0]['publishedDateTime']['displayDate']['local']}")
