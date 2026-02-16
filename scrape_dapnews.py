"""
DAP News Scraper - Scrapes all articles from dap-news.com via WordPress REST API.

Uses the WP JSON API directly (no HTML scraping needed).

Usage:
    python scrape_dapnews.py                    # Scrape all categories
    python scrape_dapnews.py --test             # Quick test on smallest category
    python scrape_dapnews.py --resume           # Resume interrupted scrape
    python scrape_dapnews.py --workers 3        # Use 3 concurrent category threads

Output:
    dapnews_data/
        articles.jsonl              - All articles (one JSON per line)
        by_category/
            national.jsonl
            international.jsonl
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
from threading import Lock
from concurrent.futures import ThreadPoolExecutor, as_completed

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── Config ──────────────────────────────────────────────────────
BASE_URL = "https://dap-news.com"
API_URL = f"{BASE_URL}/wp-json/wp/v2"
OUTPUT_DIR = "dapnews_data"
PER_PAGE = 100
REQUEST_DELAY = 0.5
REQUEST_TIMEOUT = 60
MAX_ERROR_RETRIES = 10

CATEGORIES = [
    {"slug": "national",        "id": 1,     "name": "National News"},
    {"slug": "international",   "id": 144,   "name": "International News"},
    {"slug": "covid19",         "id": 262,   "name": "Covid-19"},
    {"slug": "advertising",     "id": 147,   "name": "Advertising"},
    {"slug": "politic",         "id": 6,     "name": "Politics"},
    {"slug": "dailyevent",      "id": 4721,  "name": "Daily Events"},
    {"slug": "sport",           "id": 149,   "name": "Sports"},
    {"slug": "technology",      "id": 215,   "name": "Technology"},
    {"slug": "economic",        "id": 267,   "name": "Economics"},
    {"slug": "scholar",         "id": 278,   "name": "Scholar"},
    {"slug": "flood",           "id": 268,   "name": "Flood/Disaster"},
    {"slug": "health",          "id": 146,   "name": "Health"},
    {"slug": "seagame",         "id": 8263,  "name": "SEA Games"},
    {"slug": "entertianment",   "id": 145,   "name": "Entertainment"},
    {"slug": "en",              "id": 11635, "name": "English"},
    {"slug": "event",           "id": 12182, "name": "Events"},
    {"slug": "entrepreneur",    "id": 222,   "name": "Entrepreneur"},
    {"slug": "qansuculture",    "id": 269,   "name": "Khmer Culture"},
    {"slug": "specialedition",  "id": 214,   "name": "Special Edition"},
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}

# ── HTML stripping ──────────────────────────────────────────────
HTML_TAG_RE = re.compile(r"<[^>]+>")


def parse_json_response(resp):
    """Parse JSON from response, handling UTF-8 BOM that WordPress may include."""
    text = resp.content.decode("utf-8-sig")
    return json.loads(text)


SCRIPT_JUNK_RE = re.compile(r'["\s]*\);\s*//\]?\]>-*>\s*', re.MULTILINE)


def strip_html(text):
    """Remove HTML tags, JS ad artifacts, and decode entities to get plain text."""
    if not text:
        return ""
    text = HTML_TAG_RE.sub("", text)
    text = html_module.unescape(text)
    text = SCRIPT_JUNK_RE.sub("", text)
    text = re.sub(r"\r\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ── Session with retries ───────────────────────────────────────
def make_session():
    s = requests.Session()
    adapter = requests.adapters.HTTPAdapter(
        max_retries=requests.adapters.Retry(
            total=5, backoff_factor=2,
            status_forcelist=[429, 500, 502, 503, 504]
        )
    )
    s.mount("https://", adapter)
    s.headers.update(HEADERS)
    return s


# ── Progress ───────────────────────────────────────────────────
def load_progress(output_dir):
    path = os.path.join(output_dir, "progress.json")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"categories": {}}


def save_progress(progress, output_dir):
    path = os.path.join(output_dir, "progress.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(progress, f, indent=2)


def load_fetched_ids(output_dir):
    """Load set of already-fetched article IDs from the JSONL file."""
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


# ── Article writer (thread-safe) ──────────────────────────────
write_lock = Lock()


def write_article(record, output_dir):
    """Thread-safe append to articles.jsonl and category file."""
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with write_lock:
        with open(os.path.join(output_dir, "articles.jsonl"), "a", encoding="utf-8") as f:
            f.write(line)
        cat_dir = os.path.join(output_dir, "by_category")
        cat_file = os.path.join(cat_dir, f"{record['category_slug'] or 'unknown'}.jsonl")
        with open(cat_file, "a", encoding="utf-8") as f:
            f.write(line)


# ── Fetch one category ────────────────────────────────────────
def fetch_category(category, output_dir, fetched_ids, progress):
    """Fetch all posts for a single category via WP REST API pagination."""
    slug = category["slug"]
    cat_id = category["id"]
    cat_name = category["name"]

    # Check if this category is already fully done
    cat_progress = progress.get("categories", {}).get(slug, {})
    if cat_progress.get("done"):
        print(f"  [{slug}] Already complete ({cat_progress.get('fetched', 0):,} articles)")
        return cat_progress.get("fetched", 0)

    session = make_session()
    page = cat_progress.get("last_page", 0) + 1
    fetched = cat_progress.get("fetched", 0)
    total_pages = None

    print(f"  [{slug}] Starting from page {page}...")
    error_count = 0

    while True:
        try:
            resp = session.get(
                f"{API_URL}/posts",
                params={
                    "categories": cat_id,
                    "per_page": PER_PAGE,
                    "page": page,
                    "_fields": "id,title,content,excerpt,author,date,link",
                },
                timeout=REQUEST_TIMEOUT,
            )

            if resp.status_code == 400:
                # WP returns 400 when page exceeds total pages
                break

            resp.raise_for_status()

            if total_pages is None:
                total_pages = int(resp.headers.get("X-WP-TotalPages", 1))
                total_posts = int(resp.headers.get("X-WP-Total", 0))
                print(f"  [{slug}] {total_posts:,} posts, {total_pages} pages")

            posts = parse_json_response(resp)
            if not posts:
                break

            error_count = 0  # Reset on success
            batch_new = 0
            for post in posts:
                post_id = post["id"]
                if post_id in fetched_ids:
                    continue

                title = strip_html(post.get("title", {}).get("rendered", ""))
                text = strip_html(post.get("content", {}).get("rendered", ""))
                excerpt = strip_html(post.get("excerpt", {}).get("rendered", ""))

                if not text:
                    continue

                record = {
                    "id": post_id,
                    "title": title,
                    "text": text,
                    "excerpt": excerpt,
                    "category_slug": slug,
                    "category_name": cat_name,
                    "author_id": post.get("author", ""),
                    "date": post.get("date", ""),
                    "url": post.get("link", f"{BASE_URL}/?p={post_id}"),
                }

                write_article(record, output_dir)
                fetched_ids.add(post_id)
                fetched += 1
                batch_new += 1

            print(
                f"\r    [{slug}] page {page}/{total_pages or '?'} "
                f"| +{batch_new} new | total: {fetched:,}     ",
                end="", flush=True,
            )

            # Save per-category progress
            with write_lock:
                if "categories" not in progress:
                    progress["categories"] = {}
                progress["categories"][slug] = {
                    "last_page": page,
                    "fetched": fetched,
                    "done": page >= (total_pages or page),
                }
                save_progress(progress, output_dir)

            if page >= (total_pages or page):
                break

            page += 1
            time.sleep(REQUEST_DELAY)

        except requests.exceptions.HTTPError as e:
            if e.response is not None and e.response.status_code == 400:
                break
            error_count += 1
            if error_count > MAX_ERROR_RETRIES:
                print(f"\n    [{slug}] Too many errors, stopping at page {page}")
                break
            wait = min(5 * (2 ** (error_count - 1)), 120)
            print(f"\n    [{slug}] HTTP error at page {page}: {e}. Retry {error_count}/{MAX_ERROR_RETRIES} in {wait}s...")
            time.sleep(wait)
        except Exception as e:
            error_count += 1
            if error_count > MAX_ERROR_RETRIES:
                print(f"\n    [{slug}] Too many errors, stopping at page {page}")
                break
            wait = min(5 * (2 ** (error_count - 1)), 120)
            print(f"\n    [{slug}] Error at page {page}: {e}. Retry {error_count}/{MAX_ERROR_RETRIES} in {wait}s...")
            time.sleep(wait)

    # Mark done
    with write_lock:
        if "categories" not in progress:
            progress["categories"] = {}
        progress["categories"][slug] = {
            "last_page": page,
            "fetched": fetched,
            "done": True,
        }
        save_progress(progress, output_dir)

    print(f"\n  [{slug}] Done: {fetched:,} articles")
    return fetched


# ── Main ───────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="DAP News Scraper")
    parser.add_argument("--resume", action="store_true",
                        help="Resume from previous progress")
    parser.add_argument("--test", action="store_true",
                        help="Quick test on smallest category (specialedition)")
    parser.add_argument("--workers", type=int, default=1,
                        help="Concurrent category threads (default: 1, sequential)")
    parser.add_argument("--output", type=str, default=OUTPUT_DIR,
                        help=f"Output directory (default: {OUTPUT_DIR})")
    args = parser.parse_args()

    output_dir = args.output
    os.makedirs(os.path.join(output_dir, "by_category"), exist_ok=True)

    categories = CATEGORIES
    if args.test:
        categories = [c for c in CATEGORIES if c["slug"] == "specialedition"]

    print("=" * 60)
    print("  DAP News Scraper (WP REST API)")
    print("=" * 60)
    print(f"  Categories: {len(categories)}")
    print(f"  Workers: {args.workers}")
    print(f"  Output: {output_dir}/")
    if args.resume:
        print("  Mode: RESUME")
    if args.test:
        print("  Mode: TEST (specialedition only)")

    # Load resume state
    progress = load_progress(output_dir) if args.resume else {"categories": {}}
    fetched_ids = load_fetched_ids(output_dir) if args.resume else set()

    print(f"\n  Already fetched: {len(fetched_ids):,} articles")

    # Fetch categories
    print(f"\n{'='*60}")
    print(f"  Fetching articles from {len(categories)} categories")
    print(f"{'='*60}\n")

    start_time = time.time()
    total_fetched = 0

    if args.workers > 1:
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = {
                executor.submit(fetch_category, cat, output_dir, fetched_ids, progress): cat
                for cat in categories
            }
            for future in as_completed(futures):
                try:
                    count = future.result()
                    total_fetched += count
                except Exception as e:
                    cat = futures[future]
                    print(f"\n  [{cat['slug']}] FAILED: {e}")
    else:
        for cat in categories:
            try:
                count = fetch_category(cat, output_dir, fetched_ids, progress)
                total_fetched += count
            except Exception as e:
                print(f"\n  [{cat['slug']}] FAILED: {e}")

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
