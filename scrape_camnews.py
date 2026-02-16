"""
CamNews Scraper - Scrapes all articles from www.camnews.org via WordPress REST API.

~86K articles, paginated globally (most articles share overlapping categories).

Usage:
    python scrape_camnews.py                    # Scrape all articles
    python scrape_camnews.py --test             # Quick test (first 2 pages, ~200 articles)
    python scrape_camnews.py --resume           # Resume interrupted scrape

Output:
    camnews_data/
        articles.jsonl              - All articles (one JSON per line)
        by_category/
            khmernews.jsonl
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

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── Config ──────────────────────────────────────────────────────
BASE_URL = "https://www.camnews.org"
API_URL = f"{BASE_URL}/wp-json/wp/v2"
OUTPUT_DIR = "camnews_data"
PER_PAGE = 100
REQUEST_DELAY = 0.5
REQUEST_TIMEOUT = 60
MAX_ERROR_RETRIES = 10

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}

# ── HTML stripping ──────────────────────────────────────────────
STYLE_SCRIPT_RE = re.compile(r"<(style|script)[^>]*>.*?</\1>", re.DOTALL | re.IGNORECASE)
HTML_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(text):
    """Remove HTML tags, style/script blocks, and decode entities to get plain text."""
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
            total=5, backoff_factor=2,
            status_forcelist=[429, 500, 502, 503, 504]
        )
    )
    s.mount("https://", adapter)
    s.headers.update(HEADERS)
    return s


# ── Fetch category and author maps ────────────────────────────
def fetch_categories(session):
    """Fetch category ID→{name, slug} map."""
    cat_map = {}
    try:
        resp = session.get(
            f"{API_URL}/categories",
            params={"per_page": 100, "_fields": "id,name,slug"},
            timeout=30,
        )
        if resp.status_code == 200:
            for cat in resp.json():
                cat_map[cat["id"]] = {"name": cat["name"], "slug": cat["slug"]}
    except Exception as e:
        print(f"  Warning: could not fetch categories: {e}")
    return cat_map


def fetch_users(session):
    """Fetch user ID→name map."""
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


# ── Article writer ─────────────────────────────────────────────
write_lock = Lock()


def write_article(record, output_dir):
    """Append to articles.jsonl and category file."""
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with write_lock:
        with open(os.path.join(output_dir, "articles.jsonl"), "a", encoding="utf-8") as f:
            f.write(line)
        cat_dir = os.path.join(output_dir, "by_category")
        cat_file = os.path.join(cat_dir, f"{record['category_slug'] or 'unknown'}.jsonl")
        with open(cat_file, "a", encoding="utf-8") as f:
            f.write(line)


# ── Main scraping loop ────────────────────────────────────────
def scrape_all(session, output_dir, cat_map, user_map, fetched_ids, progress, max_pages=None):
    """Paginate through all posts via WP REST API."""
    page = progress.get("last_page", 0) + 1
    fetched = progress.get("fetched", 0)
    total_pages = None
    error_count = 0

    print(f"  Starting from page {page}...")

    while True:
        if max_pages and page > max_pages:
            break

        try:
            resp = session.get(
                f"{API_URL}/posts",
                params={
                    "per_page": PER_PAGE,
                    "page": page,
                    "_fields": "id,title,content,excerpt,author,date,link,categories",
                },
                timeout=REQUEST_TIMEOUT,
            )

            if resp.status_code == 400:
                break

            resp.raise_for_status()

            if total_pages is None:
                total_pages = int(resp.headers.get("X-WP-TotalPages", 1))
                total_posts = int(resp.headers.get("X-WP-Total", 0))
                print(f"  {total_posts:,} posts, {total_pages} pages")

            posts = resp.json()
            if not posts:
                break

            error_count = 0
            batch_new = 0

            for post in posts:
                post_id = post["id"]
                if post_id in fetched_ids:
                    continue

                title = strip_html(post.get("title", {}).get("rendered", ""))
                raw_content = post.get("content", {}).get("rendered", "")
                text = strip_html(raw_content)
                excerpt = strip_html(post.get("excerpt", {}).get("rendered", ""))

                if not text:
                    continue

                # Resolve primary category
                cat_ids = post.get("categories", [])
                # Pick most specific category (skip the catch-all khmernews if possible)
                primary_cat = {}
                for cid in cat_ids:
                    info = cat_map.get(cid, {})
                    if info.get("slug") and info["slug"] != "khmernews":
                        primary_cat = info
                        break
                if not primary_cat and cat_ids:
                    primary_cat = cat_map.get(cat_ids[0], {})

                # Resolve author
                author_name = user_map.get(post.get("author", 0), "")

                record = {
                    "id": post_id,
                    "title": title,
                    "text": text,
                    "excerpt": excerpt,
                    "category_slug": primary_cat.get("slug", "unknown"),
                    "category_name": primary_cat.get("name", ""),
                    "author": author_name,
                    "date": post.get("date", ""),
                    "url": post.get("link", f"{BASE_URL}/?p={post_id}"),
                }

                write_article(record, output_dir)
                fetched_ids.add(post_id)
                fetched += 1
                batch_new += 1

            print(
                f"\r    page {page}/{total_pages or '?'} "
                f"| +{batch_new} new | total: {fetched:,}     ",
                end="", flush=True,
            )

            # Save progress
            save_progress({"last_page": page, "fetched": fetched}, output_dir)

            if page >= (total_pages or page):
                break

            page += 1
            time.sleep(REQUEST_DELAY)

        except requests.exceptions.HTTPError as e:
            if e.response is not None and e.response.status_code == 400:
                break
            error_count += 1
            if error_count > MAX_ERROR_RETRIES:
                print(f"\n  Too many errors, stopping at page {page}")
                break
            wait = min(5 * (2 ** (error_count - 1)), 120)
            print(f"\n  HTTP error at page {page}: {e}. Retry {error_count}/{MAX_ERROR_RETRIES} in {wait}s...")
            time.sleep(wait)
        except Exception as e:
            error_count += 1
            if error_count > MAX_ERROR_RETRIES:
                print(f"\n  Too many errors, stopping at page {page}")
                break
            wait = min(5 * (2 ** (error_count - 1)), 120)
            print(f"\n  Error at page {page}: {e}. Retry {error_count}/{MAX_ERROR_RETRIES} in {wait}s...")
            time.sleep(wait)

    # Mark done
    save_progress({"last_page": page, "fetched": fetched, "done": True}, output_dir)
    print(f"\n  Done: {fetched:,} articles")
    return fetched


# ── Main ───────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="CamNews Scraper")
    parser.add_argument("--resume", action="store_true",
                        help="Resume from previous progress")
    parser.add_argument("--test", action="store_true",
                        help="Quick test (first 2 pages, ~200 articles)")
    parser.add_argument("--output", type=str, default=OUTPUT_DIR,
                        help=f"Output directory (default: {OUTPUT_DIR})")
    args = parser.parse_args()

    output_dir = args.output
    os.makedirs(os.path.join(output_dir, "by_category"), exist_ok=True)

    print("=" * 60)
    print("  CamNews Scraper (WP REST API)")
    print("=" * 60)
    print(f"  Output: {output_dir}/")
    if args.resume:
        print("  Mode: RESUME")
    if args.test:
        print("  Mode: TEST (2 pages only)")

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
    max_pages = 2 if args.test else None
    scrape_all(session, output_dir, cat_map, user_map, fetched_ids, progress, max_pages=max_pages)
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
