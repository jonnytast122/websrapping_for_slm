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

# Test offsets around the break point for social (stopped at 300)
for offset in [1, 100, 200, 201, 290, 295, 299, 300, 301, 350, 400, 500]:
    r = requests.post(GQL, headers=H, json={
        "query": query,
        "variables": {
            "pagination": {"offset": offset, "limit": 100},
            "filter": {"categorySlug": "social", "siteId": 1}
        }
    }, timeout=15)
    data = r.json()
    if "errors" in data:
        print(f"offset={offset}: ERROR - {data['errors'][0]['message']}")
    elif data["data"]["articleList"]:
        al = data["data"]["articleList"]
        count = len(al["listData"])
        total = al["pagination"]["total"]
        first_id = al["listData"][0]["id"] if al["listData"] else "N/A"
        last_id = al["listData"][-1]["id"] if al["listData"] else "N/A"
        print(f"offset={offset:>5}: got {count:>3} articles (total={total}), IDs: {first_id}..{last_id}")
    else:
        print(f"offset={offset}: NULL response")
