import requests
import json
import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
}

# Get the JS bundle
r = requests.get("https://www.khmerload.com/_next/static/chunks/pages/_app-9193100f532dbba3.js",
                  headers=HEADERS, timeout=30)
js = r.text

# Extract full GraphQL query strings (they're inside template literals)
# Look for "query ArticleListInfinite" pattern
print("=== ArticleListInfinite Query ===")
match = re.search(r'query ArticleListInfinite.*?(?="\])', js, re.DOTALL)
if match:
    query_str = match.group().replace('\\n', '\n').replace('\\t', '  ')
    print(query_str[:2000])

print("\n\n=== Article (single) Query ===")
match = re.search(r'query Article\(\$id.*?(?="\])', js, re.DOTALL)
if match:
    query_str = match.group().replace('\\n', '\n').replace('\\t', '  ')
    print(query_str[:2000])

# Now test the ArticleListInfinite query
print("\n\n=== Testing ArticleListInfinite query ===")
GQL = "https://graph-public.khmerload.com"
GQL_HEADERS = {
    "User-Agent": HEADERS["User-Agent"],
    "Content-Type": "application/json",
    "Origin": "https://www.khmerload.com",
    "Referer": "https://www.khmerload.com/",
}

# Try the articleList query
query = """
query ArticleListInfinite($pagination: PaginationInput!, $filter: ArticleListFilter!) {
  articleList(pagination: $pagination, filter: $filter) {
    listData {
      id
      siteId
      title
      summary
      category {
        slug
        name { local en }
      }
      author {
        id
        nameDisplay
      }
      publishedDateTime {
        displayDate { local en }
      }
    }
    pagination {
      page
      size
      numberOfElements
      totalElements
      totalPages
    }
  }
}
"""

variables = {
    "pagination": {"page": 1, "size": 10},
    "filter": {"categorySlug": "social", "siteId": 1}
}

try:
    r = requests.post(GQL, headers=GQL_HEADERS, json={
        "query": query,
        "variables": variables
    }, timeout=15)
    data = r.json()
    if "errors" in data:
        print(f"Errors: {json.dumps(data['errors'], indent=2)}")
    if "data" in data:
        al = data["data"].get("articleList", {})
        pagination = al.get("pagination", {})
        print(f"Pagination: {json.dumps(pagination, indent=2)}")
        articles = al.get("listData", [])
        print(f"\nArticles on page 1 ({len(articles)}):")
        for a in articles[:5]:
            print(f"  ID: {a['id']} - {a['title'][:60]}")
except Exception as e:
    print(f"Error: {e}")

# Test page 2
print("\n=== Testing page 2 ===")
variables["pagination"]["page"] = 2
try:
    r = requests.post(GQL, headers=GQL_HEADERS, json={
        "query": query,
        "variables": variables
    }, timeout=15)
    data = r.json()
    if "data" in data:
        al = data["data"].get("articleList", {})
        articles = al.get("listData", [])
        print(f"Articles on page 2 ({len(articles)}):")
        for a in articles[:5]:
            print(f"  ID: {a['id']} - {a['title'][:60]}")
except Exception as e:
    print(f"Error: {e}")

# Test getting a single article with content
print("\n\n=== Testing single Article query ===")
article_query = """
query Article($id: Int!, $siteId: Int!) {
  article(id: $id, siteId: $siteId) {
    id
    siteId
    title
    summary
    content
    category {
      slug
      name { local en }
    }
    author {
      id
      nameDisplay
    }
    publishedDateTime {
      displayDate { local en }
    }
  }
}
"""
try:
    r = requests.post(GQL, headers=GQL_HEADERS, json={
        "query": article_query,
        "variables": {"id": 210371, "siteId": 1}
    }, timeout=15)
    data = r.json()
    if "data" in data and data["data"].get("article"):
        a = data["data"]["article"]
        print(f"Title: {a['title']}")
        print(f"Author: {a.get('author', {}).get('nameDisplay', 'N/A')}")
        print(f"Category: {a.get('category', {}).get('slug', 'N/A')}")
        content = a.get("content", "")
        if content:
            cj = json.loads(content)
            blocks = cj.get("blocks", [])
            print(f"Content blocks: {len(blocks)}")
            for b in blocks[:3]:
                if b["type"] == "paragraph":
                    print(f"  [{b['type']}] {b['data']['text'][:80]}...")
except Exception as e:
    print(f"Error: {e}")
