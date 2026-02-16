import requests, json, re, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

# 1. Find all categories from the main page
print("=== Categories ===")
r = requests.get("https://news.sabay.com.kh", headers=H, timeout=15)
topics = re.findall(r'href="(/topics/[^"#]+)', r.text)
tags = re.findall(r'href="(/article/tag/[^"#]+)', r.text)
print(f"  Topics: {sorted(set(topics))}")
print(f"  Tags: {sorted(set(tags))}")

# 2. Test pagination endpoints
print("\n=== Testing pagination ===")
urls = [
    "https://news.sabay.com.kh/topics/entertainment?page=2",
    "https://news.sabay.com.kh/topics/entertainment/page/2",
    "https://news.sabay.com.kh/api/articles?topic=entertainment&page=1",
    "https://news.sabay.com.kh/ajax/topics/entertainment?page=2",
    "https://news.sabay.com.kh/more/topics/entertainment?page=2",
    "https://news.sabay.com.kh/topics/entertainment?offset=10",
]
for url in urls:
    try:
        r = requests.get(url, headers=H, timeout=10, allow_redirects=False)
        ct = r.headers.get("content-type", "")
        is_json = "json" in ct
        body_preview = r.text[:200].replace("\n", " ")
        print(f"  {r.status_code} {url}")
        if is_json:
            print(f"       JSON: {body_preview}")
        elif r.status_code == 200:
            # Count article links
            arts = re.findall(r'/article/(\d+)', r.text)
            print(f"       HTML, {len(set(arts))} unique article IDs")
    except Exception as e:
        print(f"  ERR {url}: {e}")

# 3. Test article API
print("\n=== Article API ===")
for url in [
    "https://news.sabay.com.kh/ajax/article/1362657/related",
    "https://news.sabay.com.kh/api/article/1362657",
]:
    try:
        r = requests.get(url, headers=H, timeout=10)
        ct = r.headers.get("content-type", "")
        print(f"  {r.status_code} {url} ({ct[:30]})")
        print(f"       {r.text[:300]}")
    except Exception as e:
        print(f"  ERR: {e}")

# 4. Extract current_post from an article page
print("\n=== Article current_post structure ===")
r = requests.get("https://news.sabay.com.kh/article/1362657", headers=H, timeout=15)
m = re.search(r'current_post\s*=\s*(\{.*?\});\s*\n', r.text, re.DOTALL)
if m:
    try:
        post = json.loads(m.group(1))
        print(f"  Keys: {list(post.keys())}")
        print(f"  title: {post.get('title','')[:80]}")
        print(f"  author: {post.get('author')}")
        print(f"  published_at: {post.get('published_at')}")
        print(f"  menus: {post.get('menus')}")
        detail = post.get("detail", "")
        print(f"  detail length: {len(detail)}")
        print(f"  detail preview: {detail[:200]}")
    except json.JSONDecodeError as e:
        print(f"  JSON parse error: {e}")
        print(f"  Raw: {m.group(1)[:300]}")
else:
    # Try alternate patterns
    m2 = re.search(r'current_post\s*=\s*(\{.*?\})', r.text[:50000], re.DOTALL)
    if m2:
        print(f"  Found but couldn't parse, raw: {m2.group(1)[:300]}")
    else:
        print("  current_post not found!")
        # Look for article content in other ways
        scripts = re.findall(r'current_post.*?(?=</script>)', r.text, re.DOTALL)
        print(f"  Scripts mentioning current_post: {len(scripts)}")
        if scripts:
            print(f"  First: {scripts[0][:300]}")

# 5. Check how many articles are on the entertainment page
print("\n=== Article count on category page ===")
r = requests.get("https://news.sabay.com.kh/topics/entertainment", headers=H, timeout=15)
all_ids = re.findall(r'/article/(\d+)', r.text)
unique_ids = sorted(set(all_ids), reverse=True)
print(f"  Total links: {len(all_ids)}, Unique IDs: {len(unique_ids)}")
print(f"  IDs: {unique_ids[:20]}")

# Look for any "load more" or pagination in the HTML
pagination = re.findall(r'(load.more|pagination|next.page|infinite|scroll|offset|cursor)', r.text, re.IGNORECASE)
print(f"  Pagination keywords: {pagination}")
