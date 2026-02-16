"""
Koh Santepheap Daily Scraper - Scrapes all articles from kohsantepheapdaily.com.kh

WP REST API is blocked (403), so we use:
  1. Sitemaps (wp-sitemap-posts-post-{1..155}.xml) for URL discovery (~100K articles)
  2. HTML scraping for article content

Usage:
    python scrape_kohsantepheap.py                  # Full scrape
    python scrape_kohsantepheap.py --resume         # Resume interrupted scrape
    python scrape_kohsantepheap.py --test           # Test with 1 sitemap (~500 articles)
    python scrape_kohsantepheap.py --workers 30     # Use 30 concurrent threads

Output:
    kohsantepheap_data/
        articles.jsonl              - All articles (one JSON per line)
        by_category/
            local.jsonl
            ...
        progress.json               - For resume
"""

import requests
import json
import re
import os
import sys
import time
import argparse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
from bs4 import BeautifulSoup

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── Config ──────────────────────────────────────────────────────
BASE_URL = "https://kohsantepheapdaily.com.kh"
SITEMAP_INDEX_URL = f"{BASE_URL}/wp-sitemap.xml"
OUTPUT_DIR = "kohsantepheap_data"
CONCURRENT_WORKERS = 30
BATCH_SIZE = 500

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}

# ── Parsing patterns (compiled once) ───────────────────────────
DATALAYER_RE = re.compile(
    r'var\s+dataLayer_content\s*=\s*(\{.*?\})\s*;', re.DOTALL
)
ARTICLE_ID_RE = re.compile(r'/article/(\d+)\.html')


def parse_article(html, url):
    """Extract article data from HTML page."""
    soup = BeautifulSoup(html, "html.parser")

    # Extract article ID from URL
    id_match = ARTICLE_ID_RE.search(url)
    if not id_match:
        return None
    article_id = int(id_match.group(1))

    # Title
    title_el = soup.select_one("section.article-highlight .article-recap h1")
    if not title_el:
        title_el = soup.select_one("h1")
    title = title_el.get_text(strip=True) if title_el else ""
    if not title:
        og_title = soup.find("meta", property="og:title")
        title = og_title["content"].strip() if og_title and og_title.get("content") else ""
    if not title:
        return None

    # Date from meta tag or time element
    date = ""
    date_meta = soup.find("meta", attrs={"itemprop": "datePublished"})
    if date_meta and date_meta.get("content"):
        date = date_meta["content"]
    else:
        time_el = soup.select_one("time.entry-date")
        if time_el and time_el.get("datetime"):
            date = time_el["datetime"]

    # Body text from content paragraphs (skip ad divs)
    text_parts = []
    content_el = soup.select_one("section.main-article-box .content-text")
    if content_el:
        for p in content_el.find_all("p", recursive=True):
            # Skip paragraphs inside ad divs
            if p.find_parent("div", class_=re.compile(r'^kohsa-')):
                continue
            t = p.get_text(separator=" ", strip=True)
            if t and len(t) > 5:
                text_parts.append(t)

    text = "\n\n".join(text_parts).strip()
    if not text:
        return None

    # Category and author from dataLayer_content JS variable
    category_slug = ""
    category_name = ""
    author = ""
    dl_match = DATALAYER_RE.search(html)
    if dl_match:
        try:
            # Fix JS object to valid JSON (handle trailing commas, single quotes)
            dl_str = dl_match.group(1)
            dl_data = json.loads(dl_str)
            cats = dl_data.get("pageCategory", [])
            if cats:
                category_slug = cats[0]
            terms = dl_data.get("pagePostTerms", {})
            cat_names = terms.get("category", [])
            if cat_names:
                category_name = cat_names[0]
            author = dl_data.get("pagePostAuthor", "")
        except (json.JSONDecodeError, KeyError, IndexError):
            pass

    # Fallback: reporter from HTML
    if not author:
        reporter_el = soup.select_one(".creator-box .reporter-group-1 h4 a")
        if reporter_el:
            author = reporter_el.get_text(strip=True)

    # Excerpt
    excerpt = ""
    excerpt_el = soup.select_one(".right-recap .excerp div p")
    if excerpt_el:
        excerpt = excerpt_el.get_text(strip=True)

    return {
        "id": article_id,
        "title": title,
        "text": text,
        "excerpt": excerpt,
        "category_slug": category_slug or "unknown",
        "category_name": category_name,
        "author": author,
        "date": date,
        "url": url,
    }


# ── Session with retries ─────────────────────────────────────
def make_session():
    s = requests.Session()
    adapter = requests.adapters.HTTPAdapter(
        max_retries=requests.adapters.Retry(
            total=3, backoff_factor=1,
            status_forcelist=[500, 502, 503, 504]
        ),
        pool_connections=CONCURRENT_WORKERS,
        pool_maxsize=CONCURRENT_WORKERS,
    )
    s.mount("https://", adapter)
    s.headers.update(HEADERS)
    return s


# ── Sitemap discovery ─────────────────────────────────────────
def discover_urls_from_sitemaps(session, max_sitemaps=None):
    """Fetch all article URLs from WordPress sitemaps."""
    print("  Fetching sitemap index...")
    resp = session.get(SITEMAP_INDEX_URL, timeout=30)
    resp.raise_for_status()

    root = ET.fromstring(resp.content)
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}

    # Find all post sitemap URLs
    sitemap_urls = []
    for sitemap in root.findall("sm:sitemap", ns):
        loc = sitemap.find("sm:loc", ns)
        if loc is not None and "posts-post" in loc.text:
            sitemap_urls.append(loc.text)

    sitemap_urls.sort(key=lambda u: int(re.search(r'post-(\d+)', u).group(1)))

    if max_sitemaps:
        # For test mode, take the last N sitemaps (newest articles)
        sitemap_urls = sitemap_urls[-max_sitemaps:]

    print(f"  Found {len(sitemap_urls)} post sitemaps")

    all_urls = []
    for i, sm_url in enumerate(sitemap_urls, 1):
        try:
            resp = session.get(sm_url, timeout=30)
            resp.raise_for_status()
            sm_root = ET.fromstring(resp.content)
            urls = [
                url_el.find("sm:loc", ns).text
                for url_el in sm_root.findall("sm:url", ns)
                if url_el.find("sm:loc", ns) is not None
            ]
            all_urls.extend(urls)
            print(
                f"\r    Sitemap {i}/{len(sitemap_urls)} | {len(urls)} URLs | Total: {len(all_urls):,}     ",
                end="", flush=True
            )
        except Exception as e:
            print(f"\n    Error fetching {sm_url}: {e}")

    print(f"\n  Total URLs discovered: {len(all_urls):,}")
    return all_urls


# ── Progress ───────────────────────────────────────────────────
def load_progress(output_dir):
    path = os.path.join(output_dir, "progress.json")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"found_count": 0, "sitemaps_done": False}


def save_progress(progress, output_dir):
    path = os.path.join(output_dir, "progress.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(progress, f)


def load_fetched_ids(output_dir):
    ids = set()
    jsonl_path = os.path.join(output_dir, "articles.jsonl")
    if os.path.exists(jsonl_path):
        with open(jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        ids.add(json.loads(line)["id"])
                    except (json.JSONDecodeError, KeyError):
                        pass
    return ids


# ── Thread-safe writer ────────────────────────────────────────
write_lock = Lock()


def write_articles(articles, output_dir):
    """Write a batch of articles to JSONL files (thread-safe)."""
    with write_lock:
        with open(
            os.path.join(output_dir, "articles.jsonl"), "a", encoding="utf-8"
        ) as f:
            for article in articles:
                f.write(json.dumps(article, ensure_ascii=False) + "\n")

        cat_dir = os.path.join(output_dir, "by_category")
        by_cat = {}
        for article in articles:
            cat = article.get("category_slug") or "unknown"
            by_cat.setdefault(cat, []).append(article)
        for cat, cat_articles in by_cat.items():
            with open(
                os.path.join(cat_dir, f"{cat}.jsonl"), "a", encoding="utf-8"
            ) as f:
                for article in cat_articles:
                    f.write(json.dumps(article, ensure_ascii=False) + "\n")


# ── Fetch single article ──────────────────────────────────────
def fetch_one(session, url):
    """Fetch and parse a single article. Returns parsed dict or None."""
    try:
        resp = session.get(url, timeout=20)
        if resp.status_code != 200:
            return None
        return parse_article(resp.text, url)
    except Exception:
        return None


# ── Scrape all URLs ────────────────────────────────────────────
def scrape_urls(urls, output_dir, fetched_ids, max_workers):
    """Fetch articles concurrently from a list of URLs."""
    # Filter out already-fetched
    to_fetch = []
    for url in urls:
        id_match = ARTICLE_ID_RE.search(url)
        if id_match and int(id_match.group(1)) not in fetched_ids:
            to_fetch.append(url)

    total = len(to_fetch)
    print(f"\n  Total URLs: {len(urls):,}")
    print(f"  Already fetched: {len(fetched_ids):,}")
    print(f"  To fetch: {total:,}")
    print(f"  Workers: {max_workers}")

    if total == 0:
        print("  Nothing to fetch!")
        return 0

    session = make_session()
    stats = {"checked": 0, "found": 0}
    start_time = time.time()

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        for i in range(0, total, BATCH_SIZE):
            batch_urls = to_fetch[i:i + BATCH_SIZE]
            batch_articles = []

            futures = {executor.submit(fetch_one, session, u): u for u in batch_urls}
            for future in as_completed(futures):
                result = future.result()
                if result is not None:
                    batch_articles.append(result)

            if batch_articles:
                write_articles(batch_articles, output_dir)
                for a in batch_articles:
                    fetched_ids.add(a["id"])

            stats["checked"] += len(batch_urls)
            stats["found"] += len(batch_articles)

            elapsed = time.time() - start_time
            rate = stats["checked"] / elapsed if elapsed > 0 else 0
            remaining = total - stats["checked"]
            eta_min = (remaining / rate / 60) if rate > 0 else 0
            pct = stats["checked"] / total * 100
            print(
                f"\r    Fetched: {stats['checked']:,}/{total:,} ({pct:.1f}%) "
                f"| Found: {stats['found']:,} "
                f"| {rate:.0f}/s "
                f"| ETA: {eta_min:.0f}min     ",
                end="", flush=True
            )

            # Save progress periodically
            if stats["checked"] % 2000 < BATCH_SIZE:
                save_progress({
                    "found_count": len(fetched_ids),
                    "sitemaps_done": True,
                }, output_dir)

    print(f"\n\n  Done: {stats['checked']:,} checked, {stats['found']:,} articles saved")
    return stats["found"]


# ── Main ───────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Koh Santepheap Daily Scraper")
    parser.add_argument("--resume", action="store_true",
                        help="Resume from previous progress")
    parser.add_argument("--test", action="store_true",
                        help="Test mode: scrape only the newest sitemap (~500 articles)")
    parser.add_argument("--workers", type=int, default=CONCURRENT_WORKERS,
                        help=f"Concurrent threads (default: {CONCURRENT_WORKERS})")
    parser.add_argument("--output", type=str, default=OUTPUT_DIR,
                        help=f"Output directory (default: {OUTPUT_DIR})")
    args = parser.parse_args()

    max_workers = args.workers
    output_dir = args.output
    os.makedirs(os.path.join(output_dir, "by_category"), exist_ok=True)

    print("=" * 60)
    print("  Koh Santepheap Daily Scraper (Sitemap + HTML)")
    print("=" * 60)
    print(f"  Workers: {max_workers}")
    print(f"  Output: {output_dir}/")

    # Resume
    fetched_ids = set()
    if args.resume:
        fetched_ids = load_fetched_ids(output_dir)
        print(f"  Resuming: {len(fetched_ids):,} already fetched")

    if args.test:
        print("  ** TEST MODE: newest sitemap only **\n")

    # Step 1: Discover URLs from sitemaps
    print(f"\n{'='*60}")
    print("  Step 1: Discovering article URLs from sitemaps")
    print(f"{'='*60}\n")

    session = make_session()
    max_sitemaps = 1 if args.test else None
    all_urls = discover_urls_from_sitemaps(session, max_sitemaps=max_sitemaps)

    # Step 2: Scrape articles
    print(f"\n{'='*60}")
    print("  Step 2: Scraping articles")
    print(f"{'='*60}")

    scrape_urls(all_urls, output_dir, fetched_ids, max_workers)

    # Save final progress
    save_progress({
        "found_count": len(fetched_ids),
        "sitemaps_done": True,
    }, output_dir)

    # Summary
    all_fetched = load_fetched_ids(output_dir)
    print(f"\n{'='*60}")
    print(f"  DONE!")
    print(f"  Total articles: {len(all_fetched):,}")

    cat_counts = {}
    jsonl_path = os.path.join(output_dir, "articles.jsonl")
    if os.path.exists(jsonl_path):
        with open(jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        cat = json.loads(line).get("category_slug") or "unknown"
                        cat_counts[cat] = cat_counts.get(cat, 0) + 1
                    except (json.JSONDecodeError, KeyError):
                        pass
    for cat in sorted(cat_counts, key=lambda c: cat_counts[c], reverse=True):
        print(f"    {cat}: {cat_counts[cat]:,}")

    print(f"\n  Output: {output_dir}/articles.jsonl")
    print(f"  By category: {output_dir}/by_category/")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
