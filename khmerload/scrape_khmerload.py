"""
KhmerLoad Full Scraper - Scrapes all articles from all categories via GraphQL API.

Usage:
    python scrape_khmerload.py                    # Scrape all categories
    python scrape_khmerload.py social technology   # Scrape specific categories
    python scrape_khmerload.py --resume            # Resume interrupted scrape

Output:
    scraped_data/
        articles.jsonl          - All articles (one JSON per line)
        progress.json           - Tracks scraping progress for resume
        by_category/
            social.jsonl
            celebrity-entertainment.jsonl
            ...
"""

import requests
import json
import time
import re
import os
import sys
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── Config ──────────────────────────────────────────────────────
GQL_URL = "https://graph-public.khmerload.com"
SITE_ID = 1
OUTPUT_DIR = "scraped_data"
LIST_PAGE_SIZE = 100       # articles per list request
CONCURRENT_WORKERS = 3     # parallel article fetchers
DELAY_BETWEEN_REQUESTS = 0.3  # seconds between requests per worker

ALL_CATEGORIES = [
    "social",
    "celebrity-entertainment",
    "technology",
    "knowledge",
    "sports",
    "novels",
    "vehicle",
    "business",
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Content-Type": "application/json",
    "Origin": "https://www.khmerload.com",
    "Referer": "https://www.khmerload.com/",
}

# ── GraphQL Queries ─────────────────────────────────────────────
LIST_QUERY = """
query ArticleListInfinite($pagination: PaginationInput!, $filter: ArticleListFilter!) {
  articleList(pagination: $pagination, filter: $filter) {
    listData {
      id
      title
      summary
      category { slug name { local } }
      author { id nameDisplay }
      publishedDateTime { displayDate { local } displayTime { local } }
      elapsedTime { local }
    }
    pagination { offset limit total }
  }
}
"""

ARTICLE_QUERY = """
query Article($id: Int!, $siteId: Int!) {
  article(id: $id, siteId: $siteId) {
    id
    siteId
    title
    summary
    content
    category { slug name { local } }
    author { nameDisplay }
    publishedDateTime { displayDate { local } displayTime { local } }
  }
}
"""

# ── Session with retries ───────────────────────────────────────
session = requests.Session()
adapter = requests.adapters.HTTPAdapter(
    max_retries=requests.adapters.Retry(total=3, backoff_factor=1,
                                         status_forcelist=[500, 502, 503, 504])
)
session.mount("https://", adapter)
session.headers.update(HEADERS)

# ── Progress tracking ──────────────────────────────────────────
write_lock = Lock()


def load_progress(output_dir):
    path = os.path.join(output_dir, "progress.json")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"listed": {}, "fetched_ids": []}


def save_progress(progress, output_dir):
    path = os.path.join(output_dir, "progress.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(progress, f)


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
                        obj = json.loads(line)
                        ids.add(obj["id"])
                    except (json.JSONDecodeError, KeyError):
                        pass
    return ids


# ── GraphQL helpers ────────────────────────────────────────────
def gql_list_articles(category_slug, offset, limit=LIST_PAGE_SIZE):
    """Fetch a page of article metadata (no content) from the list API."""
    resp = session.post(GQL_URL, json={
        "query": LIST_QUERY,
        "variables": {
            "pagination": {"offset": offset, "limit": limit},
            "filter": {"categorySlug": category_slug, "siteId": SITE_ID},
        }
    }, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    if "errors" in data:
        raise Exception(f"GraphQL error: {data['errors'][0]['message']}")
    al = data["data"]["articleList"]
    return al["listData"], al["pagination"]


def gql_fetch_article(article_id):
    """Fetch full article content by ID."""
    resp = session.post(GQL_URL, json={
        "query": ARTICLE_QUERY,
        "variables": {"id": article_id, "siteId": SITE_ID},
    }, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    if "errors" in data:
        return None
    return data["data"].get("article")


def parse_content(content_str):
    """Parse Editor.js content JSON into plain text."""
    if not content_str:
        return ""
    try:
        content = json.loads(content_str)
    except (json.JSONDecodeError, TypeError):
        return ""

    parts = []
    for block in content.get("blocks", []):
        btype = block.get("type", "")
        bdata = block.get("data", {})
        if btype in ("paragraph", "header"):
            text = re.sub(r"<[^>]+>", "", bdata.get("text", "")).strip()
            if text:
                parts.append(text)
        elif btype == "list":
            for item in bdata.get("items", []):
                if isinstance(item, str):
                    text = re.sub(r"<[^>]+>", "", item).strip()
                elif isinstance(item, dict):
                    text = re.sub(r"<[^>]+>", "", item.get("content", "")).strip()
                else:
                    text = ""
                if text:
                    parts.append(f"- {text}")
    return "\n\n".join(parts)


# ── Phase 1: List all article IDs ──────────────────────────────
def list_all_articles(categories, output_dir, progress):
    """Enumerate all article IDs + metadata from each category."""
    all_articles = {}  # id -> metadata dict

    for cat in categories:
        # Check if already listed
        if cat in progress["listed"]:
            cached_file = os.path.join(output_dir, f"_list_{cat}.json")
            if os.path.exists(cached_file):
                with open(cached_file, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                for a in cached:
                    all_articles[a["id"]] = a
                print(f"  [{cat}] Loaded {len(cached):,} articles from cache")
                continue

        print(f"\n  [{cat}] Listing articles...")
        cat_articles = []
        page = 1  # offset is a PAGE NUMBER (1-based), not a position
        total = None

        while True:
            try:
                articles, pagination = gql_list_articles(cat, page)
                total = pagination["total"]

                for a in articles:
                    meta = {
                        "id": a["id"],
                        "title": a.get("title", ""),
                        "summary": a.get("summary", ""),
                        "category_slug": (a.get("category") or {}).get("slug", cat),
                        "category_name": (a.get("category") or {}).get("name", {}).get("local", ""),
                        "author": (a.get("author") or {}).get("nameDisplay", ""),
                        "date": (a.get("publishedDateTime") or {}).get("displayDate", {}).get("local", ""),
                    }
                    cat_articles.append(meta)
                    all_articles[meta["id"]] = meta

                done = len(cat_articles)
                print(f"\r    {cat}: {done:,} / {total:,} listed", end="", flush=True)

                if len(articles) < LIST_PAGE_SIZE:
                    break
                page += 1
                time.sleep(DELAY_BETWEEN_REQUESTS)

            except Exception as e:
                print(f"\n    Error at page {page}: {e}. Retrying in 5s...")
                time.sleep(5)

        print(f"\n    {cat}: {len(cat_articles):,} articles listed (total: {total})")

        # Cache the list
        cache_path = os.path.join(output_dir, f"_list_{cat}.json")
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(cat_articles, f, ensure_ascii=False)
        progress["listed"][cat] = len(cat_articles)
        save_progress(progress, output_dir)

    return all_articles


# ── Phase 2: Fetch article content ─────────────────────────────
def fetch_and_save_article(article_id, metadata, output_dir):
    """Fetch full article content and append to JSONL file."""
    time.sleep(DELAY_BETWEEN_REQUESTS)

    raw = gql_fetch_article(article_id)
    if not raw:
        return None

    text = parse_content(raw.get("content", ""))
    if not text:
        return None

    record = {
        "id": raw["id"],
        "title": raw.get("title", ""),
        "text": text,
        "summary": raw.get("summary", ""),
        "category_slug": (raw.get("category") or {}).get("slug", ""),
        "category_name": (raw.get("category") or {}).get("name", {}).get("local", ""),
        "author": (raw.get("author") or {}).get("nameDisplay", ""),
        "date": (raw.get("publishedDateTime") or {}).get("displayDate", {}).get("local", ""),
        "url": f"https://www.khmerload.com/article/{raw['id']}",
    }

    # Thread-safe write to main JSONL
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with write_lock:
        with open(os.path.join(output_dir, "articles.jsonl"), "a", encoding="utf-8") as f:
            f.write(line)

        # Also write to category-specific JSONL
        cat_dir = os.path.join(output_dir, "by_category")
        os.makedirs(cat_dir, exist_ok=True)
        cat_file = os.path.join(cat_dir, f"{record['category_slug'] or 'unknown'}.jsonl")
        with open(cat_file, "a", encoding="utf-8") as f:
            f.write(line)

    return record


def fetch_all_content(all_articles, output_dir):
    """Fetch full content for all articles using concurrent workers."""
    # Load already-fetched IDs to skip
    fetched_ids = load_fetched_ids(output_dir)
    remaining = {aid: meta for aid, meta in all_articles.items() if aid not in fetched_ids}

    total = len(all_articles)
    already = len(fetched_ids)
    to_fetch = len(remaining)

    print(f"\n  Total articles: {total:,}")
    print(f"  Already fetched: {already:,}")
    print(f"  Remaining: {to_fetch:,}")

    if to_fetch == 0:
        print("  Nothing to fetch!")
        return

    success = 0
    failed = 0
    start_time = time.time()

    with ThreadPoolExecutor(max_workers=CONCURRENT_WORKERS) as executor:
        futures = {}
        for aid, meta in remaining.items():
            future = executor.submit(fetch_and_save_article, aid, meta, output_dir)
            futures[future] = aid

        for i, future in enumerate(as_completed(futures), 1):
            aid = futures[future]
            try:
                result = future.result()
                if result:
                    success += 1
                else:
                    failed += 1
            except Exception as e:
                failed += 1

            # Progress update every 50 articles
            if i % 50 == 0 or i == to_fetch:
                elapsed = time.time() - start_time
                rate = i / elapsed if elapsed > 0 else 0
                eta_sec = (to_fetch - i) / rate if rate > 0 else 0
                eta_min = eta_sec / 60
                print(
                    f"\r    Progress: {already + i:,}/{total:,} "
                    f"({success} ok, {failed} fail) "
                    f"[{rate:.1f}/s, ETA: {eta_min:.0f}min]     ",
                    end="", flush=True
                )

    print(f"\n\n  Fetching complete: {success:,} ok, {failed:,} failed")


# ── Main ───────────────────────────────────────────────────────
def main():
    global CONCURRENT_WORKERS, DELAY_BETWEEN_REQUESTS, OUTPUT_DIR

    parser = argparse.ArgumentParser(description="KhmerLoad Article Scraper")
    parser.add_argument("categories", nargs="*", default=None,
                        help="Categories to scrape (default: all)")
    parser.add_argument("--resume", action="store_true",
                        help="Resume from previous progress")
    parser.add_argument("--list-only", action="store_true",
                        help="Only list article IDs, don't fetch content")
    parser.add_argument("--workers", type=int, default=CONCURRENT_WORKERS,
                        help=f"Number of concurrent workers (default: {CONCURRENT_WORKERS})")
    parser.add_argument("--delay", type=float, default=DELAY_BETWEEN_REQUESTS,
                        help=f"Delay between requests in seconds (default: {DELAY_BETWEEN_REQUESTS})")
    parser.add_argument("--output", type=str, default=OUTPUT_DIR,
                        help=f"Output directory (default: {OUTPUT_DIR})")
    args = parser.parse_args()

    CONCURRENT_WORKERS = args.workers
    DELAY_BETWEEN_REQUESTS = args.delay
    OUTPUT_DIR = args.output

    categories = args.categories if args.categories else ALL_CATEGORIES
    # Validate categories
    for cat in categories:
        if cat not in ALL_CATEGORIES:
            print(f"Unknown category: {cat}")
            print(f"Available: {', '.join(ALL_CATEGORIES)}")
            sys.exit(1)

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    print("=" * 60)
    print("  KhmerLoad Scraper")
    print("=" * 60)
    print(f"  Categories: {', '.join(categories)}")
    print(f"  Workers: {CONCURRENT_WORKERS}")
    print(f"  Delay: {DELAY_BETWEEN_REQUESTS}s")
    print(f"  Output: {OUTPUT_DIR}/")
    if args.resume:
        print("  Mode: RESUME")

    # Load or init progress
    progress = load_progress(OUTPUT_DIR) if args.resume else {"listed": {}, "fetched_ids": []}

    # Phase 1: List all articles
    print(f"\n{'='*60}")
    print(f"  Phase 1: Listing articles from {len(categories)} categories")
    print(f"{'='*60}")
    all_articles = list_all_articles(categories, OUTPUT_DIR, progress)
    print(f"\n  Total unique articles found: {len(all_articles):,}")

    if args.list_only:
        print("\n  --list-only flag set. Skipping content fetching.")
        return

    # Phase 2: Fetch full content
    print(f"\n{'='*60}")
    print(f"  Phase 2: Fetching article content")
    print(f"{'='*60}")
    fetch_all_content(all_articles, OUTPUT_DIR)

    # Summary
    fetched = load_fetched_ids(OUTPUT_DIR)
    print(f"\n{'='*60}")
    print(f"  DONE!")
    print(f"  Total articles with content: {len(fetched):,}")
    print(f"  Output: {OUTPUT_DIR}/articles.jsonl")
    print(f"  By category: {OUTPUT_DIR}/by_category/")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
