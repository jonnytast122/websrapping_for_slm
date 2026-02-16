"""
Nokor Wat News Scraper - Scrapes all articles from nokorwatnews.com via WordPress REST API.

~161K articles. HTTP only (no HTTPS). Concurrent page fetching for speed.

Usage:
    python scrape_nokorwat.py                   # Scrape all articles
    python scrape_nokorwat.py --test            # Quick test (first 5 pages)
    python scrape_nokorwat.py --resume          # Resume interrupted scrape
    python scrape_nokorwat.py --workers 10      # Use 10 concurrent page fetchers

Output:
    nokorwat_data/
        articles.jsonl              - All articles (one JSON per line)
        by_category/
            nationalnews.jsonl
            ...
        progress.json               - For resume
"""

import requests
import json
import re
import os
import sys
import time
import html as html_module
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── Config ──────────────────────────────────────────────────────
BASE_URL = "http://nokorwatnews.com"
API_URL = f"{BASE_URL}/wp-json/wp/v2"
OUTPUT_DIR = "nokorwat_data"
PER_PAGE = 100
CONCURRENT_WORKERS = 50
REQUEST_TIMEOUT = 60
MAX_ERROR_RETRIES = 10
BATCH_PAGES = 50  # fetch this many pages per batch

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}

# ── HTML stripping ──────────────────────────────────────────────
STYLE_SCRIPT_RE = re.compile(r"<(style|script)[^>]*>.*?</\1>", re.DOTALL | re.IGNORECASE)
HTML_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(text):
    if not text:
        return ""
    text = STYLE_SCRIPT_RE.sub("", text)
    text = HTML_TAG_RE.sub("", text)
    text = html_module.unescape(text)
    text = re.sub(r"\r\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ── Session with retries ───────────────────────────────────────
def make_session():
    s = requests.Session()
    adapter = requests.adapters.HTTPAdapter(
        max_retries=requests.adapters.Retry(
            total=3, backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504]
        ),
        pool_connections=CONCURRENT_WORKERS,
        pool_maxsize=CONCURRENT_WORKERS,
    )
    s.mount("http://", adapter)
    s.headers.update(HEADERS)
    return s


# ── Fetch category and author maps ────────────────────────────
def fetch_categories(session):
    cat_map = {}
    page = 1
    while True:
        try:
            resp = session.get(
                f"{API_URL}/categories",
                params={"per_page": 100, "page": page, "_fields": "id,name,slug"},
                timeout=30,
            )
            if resp.status_code != 200:
                break
            cats = resp.json()
            if not cats:
                break
            for cat in cats:
                cat_map[cat["id"]] = {"name": cat["name"], "slug": cat["slug"]}
            page += 1
        except Exception:
            break
    return cat_map


def fetch_users(session):
    user_map = {}
    try:
        resp = session.get(
            f"{API_URL}/users",
            params={"per_page": 100, "_fields": "id,name"},
            timeout=30,
        )
        if resp.status_code == 200:
            for user in resp.json():
                user_map[user["id"]] = user["name"]
    except Exception:
        pass
    return user_map


# ── Progress ───────────────────────────────────────────────────
def load_progress(output_dir):
    path = os.path.join(output_dir, "progress.json")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"last_page": 0, "fetched": 0}


def save_progress(progress, output_dir):
    path = os.path.join(output_dir, "progress.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(progress, f, indent=2)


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


# ── Fetch a single page ───────────────────────────────────────
def fetch_page(session, page_num):
    """Fetch one page of posts from the API. Returns (page_num, posts_list) or (page_num, None)."""
    try:
        resp = session.get(
            f"{API_URL}/posts",
            params={
                "per_page": PER_PAGE,
                "page": page_num,
                "_fields": "id,title,content,excerpt,author,date,link,categories",
            },
            timeout=REQUEST_TIMEOUT,
        )
        if resp.status_code == 400:
            return page_num, None
        resp.raise_for_status()
        total_pages = int(resp.headers.get("X-WP-TotalPages", 0))
        total_posts = int(resp.headers.get("X-WP-Total", 0))
        return page_num, {"posts": resp.json(), "total_pages": total_pages, "total_posts": total_posts}
    except Exception as e:
        return page_num, None


def process_posts(posts, cat_map, user_map, fetched_ids):
    """Process a list of raw API posts into records. Returns list of records."""
    records = []
    for post in posts:
        post_id = post["id"]
        if post_id in fetched_ids:
            continue

        title = strip_html(post.get("title", {}).get("rendered", ""))
        text = strip_html(post.get("content", {}).get("rendered", ""))
        excerpt = strip_html(post.get("excerpt", {}).get("rendered", ""))

        if not text:
            continue

        cat_ids = post.get("categories", [])
        primary_cat = {}
        for cid in cat_ids:
            info = cat_map.get(cid, {})
            if info.get("slug") and cid != 21:
                primary_cat = info
                break
        if not primary_cat and cat_ids:
            primary_cat = cat_map.get(cat_ids[0], {})

        author_name = user_map.get(post.get("author", 0), "")

        records.append({
            "id": post_id,
            "title": title,
            "text": text,
            "excerpt": excerpt,
            "category_slug": primary_cat.get("slug", "unknown"),
            "category_name": primary_cat.get("name", ""),
            "author": author_name,
            "date": post.get("date", ""),
            "url": post.get("link", f"{BASE_URL}/archives/{post_id}"),
        })
        fetched_ids.add(post_id)
    return records


# ── Main scraping loop ────────────────────────────────────────
def scrape_all(output_dir, cat_map, user_map, fetched_ids, start_page, max_workers, max_pages=None):
    # First, fetch page 1 to get total_pages
    session = make_session()
    print(f"  Probing page 1 for total count...")
    _, result = fetch_page(session, 1)
    if not result:
        print("  ERROR: Could not fetch page 1")
        return 0

    total_pages = result["total_pages"]
    total_posts = result["total_posts"]
    print(f"  {total_posts:,} posts, {total_pages:,} pages")

    # Process page 1 if we haven't already
    fetched = len(fetched_ids)
    if start_page <= 1:
        records = process_posts(result["posts"], cat_map, user_map, fetched_ids)
        if records:
            write_articles(records, output_dir)
            fetched += len(records)
        start_page = 2

    end_page = min(total_pages, max_pages) if max_pages else total_pages

    # Fetch remaining pages in concurrent batches
    pages_to_fetch = list(range(start_page, end_page + 1))
    total_remaining = len(pages_to_fetch)

    if total_remaining == 0:
        print("  Nothing to fetch!")
        return fetched

    print(f"  Pages {start_page} to {end_page} ({total_remaining:,} pages, {max_workers} workers)")

    start_time = time.time()
    pages_done = 0

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        for batch_start in range(0, total_remaining, BATCH_PAGES):
            batch = pages_to_fetch[batch_start:batch_start + BATCH_PAGES]

            futures = {executor.submit(fetch_page, session, p): p for p in batch}
            batch_records = []

            for future in as_completed(futures):
                page_num, result = future.result()
                if result and result["posts"]:
                    records = process_posts(result["posts"], cat_map, user_map, fetched_ids)
                    batch_records.extend(records)

            if batch_records:
                write_articles(batch_records, output_dir)
                fetched += len(batch_records)

            pages_done += len(batch)
            highest_page = max(batch)

            # Save progress
            save_progress({"last_page": highest_page, "fetched": fetched}, output_dir)

            elapsed = time.time() - start_time
            rate = pages_done / elapsed if elapsed > 0 else 0
            remaining = total_remaining - pages_done
            eta_min = (remaining / rate / 60) if rate > 0 else 0
            pct = pages_done / total_remaining * 100
            print(
                f"\r    Pages: {pages_done:,}/{total_remaining:,} ({pct:.1f}%) "
                f"| Articles: {fetched:,} "
                f"| {rate:.1f} pages/s "
                f"| ETA: {eta_min:.0f}min     ",
                end="", flush=True
            )

    save_progress({"last_page": end_page, "fetched": fetched, "done": True}, output_dir)
    print(f"\n\n  Done: {fetched:,} articles")
    return fetched


# ── Main ───────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Nokor Wat News Scraper")
    parser.add_argument("--resume", action="store_true",
                        help="Resume from previous progress")
    parser.add_argument("--test", action="store_true",
                        help="Quick test (first 5 pages)")
    parser.add_argument("--workers", type=int, default=CONCURRENT_WORKERS,
                        help=f"Concurrent page fetchers (default: {CONCURRENT_WORKERS})")
    parser.add_argument("--output", type=str, default=OUTPUT_DIR,
                        help=f"Output directory (default: {OUTPUT_DIR})")
    args = parser.parse_args()

    output_dir = args.output
    os.makedirs(os.path.join(output_dir, "by_category"), exist_ok=True)

    print("=" * 60)
    print("  Nokor Wat News Scraper (WP REST API)")
    print("=" * 60)
    print(f"  Workers: {args.workers}")
    print(f"  Output: {output_dir}/")
    if args.resume:
        print("  Mode: RESUME")
    if args.test:
        print("  Mode: TEST (5 pages only)")

    # Load resume state
    progress = load_progress(output_dir) if args.resume else {"last_page": 0, "fetched": 0}
    fetched_ids = load_fetched_ids(output_dir) if args.resume else set()

    print(f"  Already fetched: {len(fetched_ids):,} articles")

    session = make_session()

    # Fetch category and user maps
    print(f"\n  Fetching categories and users...")
    cat_map = fetch_categories(session)
    user_map = fetch_users(session)
    print(f"  Categories: {len(cat_map)}, Users: {len(user_map)}")

    # Scrape
    print(f"\n{'='*60}")
    print(f"  Fetching articles")
    print(f"{'='*60}\n")

    start_time = time.time()
    start_page = progress.get("last_page", 0) + 1
    max_pages = 5 if args.test else None
    scrape_all(output_dir, cat_map, user_map, fetched_ids, start_page, args.workers, max_pages=max_pages)
    elapsed = time.time() - start_time

    # Summary
    all_fetched = load_fetched_ids(output_dir)
    print(f"\n{'='*60}")
    print(f"  DONE!")
    print(f"  Total articles: {len(all_fetched):,}")
    print(f"  Time: {elapsed/60:.1f} minutes")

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
