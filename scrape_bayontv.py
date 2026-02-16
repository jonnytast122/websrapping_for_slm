"""
Bayon TV Scraper - Scrapes articles from bayontv.com.kh via WordPress REST API.

Only scrapes these categories:
  - news (201): ព័ត៌មាន
  - drama (202): ភាពយន្ដ
  - entertainmentent (203): កម្សាន្ដ
  - sport (204): កីឡា
  - concert-bayontv (206): តន្រ្ដី
  - event (208): ព្រឹត្តិការណ៍

Usage:
    python scrape_bayontv.py                    # Scrape all articles
    python scrape_bayontv.py --test             # Quick test (first 2 pages per category)
    python scrape_bayontv.py --resume           # Resume interrupted scrape

Output:
    bayontv_data/
        articles.jsonl              - All articles (one JSON per line)
        by_category/
            news.jsonl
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

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── Config ──────────────────────────────────────────────────────
BASE_URL = "https://bayontv.com.kh"
API_URL = f"{BASE_URL}/wp-json/wp/v2"
OUTPUT_DIR = "bayontv_data"
PER_PAGE = 100
REQUEST_DELAY = 0.3
REQUEST_TIMEOUT = 60
MAX_ERROR_RETRIES = 10

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}

# Categories to scrape: parent categories + their children
# Format: (cat_id, slug, display_name, [child_ids])
CATEGORIES = [
    (201, "news",              "ព័ត៌មាន",           [504, 506, 543]),    # +local, economic, international
    (202, "drama",             "ភាពយន្ដ",            [209, 210, 211, 212]), # +khmer, k, indian, thai drama
    (203, "entertainmentent",  "កម្សាន្ដ",            [213, 214, 215]),    # +funny-house, chachacha, weekend-comedy
    (204, "sport",             "កីឡា",               [225, 495, 496, 497]), # +boxing, football
    (206, "concert-bayontv",   "តន្រ្ដី",              []),
    (208, "event",             "ព្រឹត្តិការណ៍",          []),
]

# All allowed category IDs (parents + children) for reference
ALLOWED_CAT_IDS = set()
for _, _, _, children in CATEGORIES:
    ALLOWED_CAT_IDS.update(children)
for cat_id, _, _, _ in CATEGORIES:
    ALLOWED_CAT_IDS.add(cat_id)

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
            total=5, backoff_factor=2,
            status_forcelist=[429, 500, 502, 503, 504]
        )
    )
    s.mount("https://", adapter)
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
    return {}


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
def write_article(record, output_dir):
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with open(os.path.join(output_dir, "articles.jsonl"), "a", encoding="utf-8") as f:
        f.write(line)
    cat_dir = os.path.join(output_dir, "by_category")
    cat_file = os.path.join(cat_dir, f"{record['category_slug'] or 'unknown'}.jsonl")
    with open(cat_file, "a", encoding="utf-8") as f:
        f.write(line)


# ── Scrape one category (parent + children) ──────────────────
def scrape_category(session, cat_id, cat_slug, cat_display, child_ids, output_dir, cat_map, user_map, fetched_ids, progress, max_pages=None):
    cat_key = f"cat_{cat_id}_last_page"
    page = progress.get(cat_key, 0) + 1
    total_pages = None
    error_count = 0
    fetched = 0

    # Query parent + children together
    all_cat_ids = [cat_id] + child_ids
    cat_filter = ",".join(str(c) for c in all_cat_ids)

    print(f"\n  [{cat_slug}] {cat_display} - starting from page {page}")

    while True:
        if max_pages and page > max_pages:
            break

        try:
            resp = session.get(
                f"{API_URL}/posts",
                params={
                    "per_page": PER_PAGE,
                    "page": page,
                    "categories": cat_filter,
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
                print(f"  [{cat_slug}] {total_posts:,} posts, {total_pages} pages")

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
                text = strip_html(post.get("content", {}).get("rendered", ""))
                excerpt = strip_html(post.get("excerpt", {}).get("rendered", ""))

                if not text:
                    continue

                # Use the parent category slug for grouping
                primary_cat = {"slug": cat_slug, "name": cat_display}

                author_name = user_map.get(post.get("author", 0), "")

                record = {
                    "id": post_id,
                    "title": title,
                    "text": text,
                    "excerpt": excerpt,
                    "category_slug": primary_cat.get("slug", cat_slug),
                    "category_name": primary_cat.get("name", cat_display),
                    "author": author_name,
                    "date": post.get("date", ""),
                    "url": post.get("link", f"{BASE_URL}/news/{post_id}/"),
                }

                write_article(record, output_dir)
                fetched_ids.add(post_id)
                fetched += 1
                batch_new += 1

            print(
                f"\r  [{cat_slug}] page {page}/{total_pages or '?'} "
                f"| +{batch_new} new | cat total: {fetched:,}     ",
                end="", flush=True,
            )

            progress[cat_key] = page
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
                print(f"\n  [{cat_slug}] Too many errors, stopping at page {page}")
                break
            wait = min(5 * (2 ** (error_count - 1)), 120)
            print(f"\n  [{cat_slug}] HTTP error at page {page}: {e}. Retry {error_count}/{MAX_ERROR_RETRIES} in {wait}s...")
            time.sleep(wait)
        except Exception as e:
            error_count += 1
            if error_count > MAX_ERROR_RETRIES:
                print(f"\n  [{cat_slug}] Too many errors, stopping at page {page}")
                break
            wait = min(5 * (2 ** (error_count - 1)), 120)
            print(f"\n  [{cat_slug}] Error at page {page}: {e}. Retry {error_count}/{MAX_ERROR_RETRIES} in {wait}s...")
            time.sleep(wait)

    print(f"\n  [{cat_slug}] Done: {fetched:,} articles")
    return fetched


# ── Main ───────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Bayon TV Scraper")
    parser.add_argument("--resume", action="store_true",
                        help="Resume from previous progress")
    parser.add_argument("--test", action="store_true",
                        help="Quick test (first 2 pages per category)")
    parser.add_argument("--output", type=str, default=OUTPUT_DIR,
                        help=f"Output directory (default: {OUTPUT_DIR})")
    args = parser.parse_args()

    output_dir = args.output
    os.makedirs(os.path.join(output_dir, "by_category"), exist_ok=True)

    print("=" * 60)
    print("  Bayon TV Scraper (WP REST API)")
    print("=" * 60)
    print(f"  Output: {output_dir}/")
    print(f"  Categories: {', '.join(slug for _, slug, _, _ in CATEGORIES)}")
    if args.resume:
        print("  Mode: RESUME")
    if args.test:
        print("  Mode: TEST (2 pages per category)")

    # Load resume state
    progress = load_progress(output_dir) if args.resume else {}
    fetched_ids = load_fetched_ids(output_dir) if args.resume else set()

    print(f"  Already fetched: {len(fetched_ids):,} articles")

    session = make_session()

    # Fetch category and user maps
    print(f"\n  Fetching categories and users...")
    cat_map = fetch_categories(session)
    user_map = fetch_users(session)
    print(f"  Users: {len(user_map)}")

    # Scrape each allowed category
    print(f"\n{'='*60}")
    print(f"  Fetching articles by category")
    print(f"{'='*60}")

    start_time = time.time()
    max_pages = 2 if args.test else None
    total_fetched = 0

    for cat_id, cat_slug, cat_display, child_ids in CATEGORIES:
        n = scrape_category(
            session, cat_id, cat_slug, cat_display, child_ids, output_dir,
            cat_map, user_map, fetched_ids, progress,
            max_pages=max_pages,
        )
        total_fetched += n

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
