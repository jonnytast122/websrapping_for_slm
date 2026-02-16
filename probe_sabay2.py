import requests, json, re, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

# 1. Check sitemap
print("=== Sitemap ===")
for url in [
    "https://news.sabay.com.kh/sitemap.xml",
    "https://news.sabay.com.kh/robots.txt",
    "https://news.sabay.com.kh/sitemap_index.xml",
]:
    try:
        r = requests.get(url, headers=H, timeout=10)
        print(f"  {r.status_code} {url}")
        if r.status_code == 200:
            print(f"       {r.text[:500]}")
    except:
        print(f"  ERR {url}")

# 2. Find all categories from main page HTML
print("\n=== Categories from main page ===")
r = requests.get("https://news.sabay.com.kh", headers=H, timeout=15)
# Look for nav/menu links
links = re.findall(r'href=["\']([^"\']*(?:topics|tag)[^"\']*)["\']', r.text)
print(f"  Topic/tag links: {sorted(set(links))}")

# Also check full nav structure
nav_links = re.findall(r'href=["\']/((?:topics|article/tag)/[^"\'#]+)', r.text)
print(f"  Nav links: {sorted(set(nav_links))}")

# 3. Test article ID ranges - what's the lowest and highest valid ID?
print("\n=== Article ID range test ===")
for aid in [1, 100, 1000, 10000, 100000, 500000, 1000000, 1300000, 1360000, 1362700]:
    try:
        r = requests.get(f"https://news.sabay.com.kh/article/{aid}", headers=H, timeout=10)
        if r.status_code == 200 and "current_post" in r.text:
            m = re.search(r'"title"\s*:\s*"([^"]*)"', r.text)
            title = m.group(1)[:50] if m else "?"
            print(f"  ID {aid:>8}: EXISTS - {title}")
        else:
            print(f"  ID {aid:>8}: {r.status_code} (no article)")
    except:
        print(f"  ID {aid:>8}: ERROR")

# 4. Check if there's a search or listing API
print("\n=== Search/List API ===")
for url in [
    "https://news.sabay.com.kh/search?q=test",
    "https://news.sabay.com.kh/ajax/search?q=test",
    "https://news.sabay.com.kh/ajax/topics/entertainment",
    "https://news.sabay.com.kh/ajax/latest",
    "https://news.sabay.com.kh/ajax/articles?page=1&topic=entertainment",
    "https://news.sabay.com.kh/feed",
    "https://news.sabay.com.kh/rss",
    "https://news.sabay.com.kh/feed/entertainment",
]:
    try:
        r = requests.get(url, headers=H, timeout=10, allow_redirects=False)
        ct = r.headers.get("content-type", "")[:40]
        art_count = len(set(re.findall(r'/article/(\d+)', r.text)))
        print(f"  {r.status_code} {url} ({ct}) arts={art_count}")
    except Exception as e:
        print(f"  ERR {url}: {e}")
