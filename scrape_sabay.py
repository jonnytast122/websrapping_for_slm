"""
Sabay News Scraper - Scrapes all articles from news.sabay.com.kh

Two-phase approach:
  1. Discover article IDs via AJAX pagination (fast, ~4K recent articles)
  2. Scan remaining ID range for older articles (newest first, high→low)

Usage:
    python scrape_sabay.py                     # Scrape all (full ID scan)
    python scrape_sabay.py --resume            # Resume interrupted scrape
    python scrape_sabay.py --workers 50        # Use 50 concurrent threads

Output:
    sabay_data/
        articles.jsonl              - All articles (one JSON per line)
        by_category/
            entertainment.jsonl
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
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── Config ──────────────────────────────────────────────────────
BASE_URL = "https://news.sabay.com.kh"
OUTPUT_DIR = "sabay_data"
CONCURRENT_WORKERS = 50
BATCH_SIZE = 1000

ID_START = 1
ID_END = 1363000

CATEGORIES = ["entertainment", "technology", "life", "sport"]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}

# ── Parsing (compiled once) ────────────────────────────────────
CURRENT_POST_RE = re.compile(
    r'current_post\s*=\s*(\{.*?\});\s*$', re.DOTALL | re.MULTILINE
)
HTML_TAG_RE = re.compile(r'<[^>]+>')
IMAGE_MD_RE = re.compile(r'!\[([^\]]*)\]\([^)]*\)')
ARTICLE_ID_RE = re.compile(r'/article/(\d+)')


def parse_article(html, article_id):
    """Extract article data from the current_post JS variable."""
    match = CURRENT_POST_RE.search(html)
    if not match:
        return None
    try:
        post = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None

    menus = post.get("menus") or {}
    sabay_menu = menus.get("sabay_news") or {}

    detail = post.get("detail", "")
    detail = IMAGE_MD_RE.sub("", detail)
    detail = HTML_TAG_RE.sub("", detail)
    detail = re.sub(r'\n{3,}', '\n\n', detail).strip()
    if not detail:
        return None

    return {
        "id": post.get("id", article_id),
        "title": post.get("title", ""),
        "text": detail,
        "excerpt": post.get("excerpt", ""),
        "category_slug": sabay_menu.get("slug", ""),
        "category_name": sabay_menu.get("name", ""),
        "author": (post.get("author") or {}).get("name", ""),
        "published_at": post.get("published_at", ""),
        "tags": [t.get("name", "") for t in (post.get("tags") or [])],
        "url": f"{BASE_URL}/article/{post.get('id', article_id)}",
    }


# ── Session with retries ─────────────────────────────────────
def make_session():
    s = requests.Session()
    adapter = requests.adapters.HTTPAdapter(
        max_retries=requests.adapters.Retry(
            total=3, backoff_factor=0.5,
            status_forcelist=[500, 502, 503, 504]
        ),
        pool_connections=CONCURRENT_WORKERS,
        pool_maxsize=CONCURRENT_WORKERS,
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
    return {}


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


# ── Phase 1: Discover IDs via AJAX pagination ─────────────────
def discover_ids_ajax(session):
    """Crawl /ajax/{category}/new/{page} to find article IDs."""
    all_ids = set()

    for cat in CATEGORIES:
        cat_ids = set()
        page = 1
        empty_count = 0

        while empty_count < 2:
            try:
                resp = session.get(
                    f"{BASE_URL}/ajax/{cat}/new/{page}", timeout=15
                )
                if resp.status_code != 200:
                    break
                ids = set(int(x) for x in ARTICLE_ID_RE.findall(resp.text))
                if not ids:
                    empty_count += 1
                else:
                    empty_count = 0
                    cat_ids.update(ids)
                page += 1
            except Exception:
                break

        all_ids.update(cat_ids)
        print(f"    {cat}: {len(cat_ids)} IDs from {page - 1} pages")

    return all_ids


def seed_ids_from_categories(session):
    """Seed IDs from category landing pages and tags."""
    all_ids = set()

    for cat in CATEGORIES:
        try:
            resp = session.get(f"{BASE_URL}/topics/{cat}", timeout=15)
            ids = set(int(x) for x in ARTICLE_ID_RE.findall(resp.text))
            all_ids.update(ids)
            print(f"    {cat}: {len(ids)} visible")
        except Exception as e:
            print(f"    {cat}: error - {e}")

    for tag in ["autotalk", "video-clip"]:
        try:
            resp = session.get(f"{BASE_URL}/article/tag/{tag}", timeout=15)
            ids = set(int(x) for x in ARTICLE_ID_RE.findall(resp.text))
            all_ids.update(ids)
            print(f"    tag/{tag}: {len(ids)} visible")
        except Exception:
            pass

    return all_ids


# ── Phase 2: Fetch articles ──────────────────────────────────
def fetch_one(session, article_id):
    """Fetch a single article. Returns parsed dict or None."""
    try:
        resp = session.get(f"{BASE_URL}/article/{article_id}", timeout=15)
        if resp.status_code != 200:
            return None
        html = resp.text
        if "current_post" not in html:
            return None
        return parse_article(html, article_id)
    except Exception:
        return None


def fetch_batch(session, ids, output_dir, fetched_ids, max_workers, label=""):
    """Fetch a list of known article IDs concurrently."""
    to_fetch = [aid for aid in ids if aid not in fetched_ids]
    if not to_fetch:
        return 0

    print(f"\n  {label}Fetching {len(to_fetch):,} articles ({max_workers} workers)...")
    found = 0
    start_time = time.time()

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(fetch_one, session, aid): aid for aid in to_fetch}
        batch_buf = []

        for i, future in enumerate(as_completed(futures), 1):
            result = future.result()
            if result is not None:
                batch_buf.append(result)
                fetched_ids.add(result["id"])
                found += 1

            # Flush every 100 articles
            if len(batch_buf) >= 100:
                write_articles(batch_buf, output_dir)
                batch_buf = []

            if i % 500 == 0 or i == len(to_fetch):
                elapsed = time.time() - start_time
                rate = i / elapsed if elapsed > 0 else 0
                eta_min = ((len(to_fetch) - i) / rate / 60) if rate > 0 else 0
                print(
                    f"\r    {label}{i:,}/{len(to_fetch):,} "
                    f"| Found: {found:,} "
                    f"| {rate:.0f}/s "
                    f"| ETA: {eta_min:.0f}min     ",
                    end="", flush=True
                )

        if batch_buf:
            write_articles(batch_buf, output_dir)

    print(f"\n  {label}Done: {found:,} articles fetched")
    return found


def scan_all(id_start, id_end, output_dir, fetched_ids, max_workers):
    """Scan full ID range for articles, newest first (high→low)."""
    ids_to_scan = [aid for aid in range(id_end, id_start - 1, -1) if aid not in fetched_ids]
    total = len(ids_to_scan)

    print(f"\n  ID range: {id_end:,} → {id_start:,} (newest first)")
    print(f"  Already fetched: {len(fetched_ids):,}")
    print(f"  To scan: {total:,}")
    print(f"  Workers: {max_workers}")

    if total == 0:
        print("  Nothing to scan!")
        return 0

    session = make_session()
    stats = {"checked": 0, "found": 0}
    start_time = time.time()

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        for i in range(0, total, BATCH_SIZE):
            batch = ids_to_scan[i:i + BATCH_SIZE]
            batch_articles = []

            futures = {executor.submit(fetch_one, session, aid): aid for aid in batch}
            for future in as_completed(futures):
                result = future.result()
                if result is not None:
                    batch_articles.append(result)

            if batch_articles:
                write_articles(batch_articles, output_dir)
                for a in batch_articles:
                    fetched_ids.add(a["id"])

            stats["checked"] += len(batch)
            stats["found"] += len(batch_articles)

            elapsed = time.time() - start_time
            rate = stats["checked"] / elapsed if elapsed > 0 else 0
            remaining = total - stats["checked"]
            eta_min = (remaining / rate / 60) if rate > 0 else 0
            pct = stats["checked"] / total * 100
            current_id = batch[-1]
            print(
                f"\r    Scanned: {stats['checked']:,}/{total:,} ({pct:.1f}%) "
                f"| ID: {current_id:,} "
                f"| Found: {stats['found']:,} "
                f"| {rate:.0f} IDs/s "
                f"| ETA: {eta_min:.0f}min     ",
                end="", flush=True
            )

            # Save progress periodically
            if stats["checked"] % 5000 < BATCH_SIZE:
                save_progress({
                    "scanned_down_to": current_id,
                    "found_count": stats["found"] + len(fetched_ids)
                }, output_dir)

    print(f"\n\n  Scan complete: {stats['checked']:,} checked, {stats['found']:,} articles found")
    return stats["found"]


# ── Main ───────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Sabay News Scraper")
    parser.add_argument("--resume", action="store_true",
                        help="Resume from previous progress")
    parser.add_argument("--workers", type=int, default=CONCURRENT_WORKERS,
                        help=f"Concurrent threads (default: {CONCURRENT_WORKERS})")
    parser.add_argument("--output", type=str, default=OUTPUT_DIR,
                        help=f"Output directory (default: {OUTPUT_DIR})")
    parser.add_argument("--start-id", type=int, default=ID_START)
    parser.add_argument("--end-id", type=int, default=ID_END)
    args = parser.parse_args()

    max_workers = args.workers
    output_dir = args.output
    os.makedirs(os.path.join(output_dir, "by_category"), exist_ok=True)

    print("=" * 60)
    print("  Sabay News Scraper")
    print("=" * 60)
    print(f"  Workers: {max_workers}")
    print(f"  Output: {output_dir}/")

    session = make_session()

    # Load existing articles to avoid duplicates
    fetched_ids = load_fetched_ids(output_dir)

    # Resume: pick up from where we left off
    if args.resume:
        progress = load_progress(output_dir)
        scanned_down_to = progress.get("scanned_down_to")
        if scanned_down_to and scanned_down_to < args.end_id:
            args.end_id = scanned_down_to - 1
        print(f"  Resuming: {len(fetched_ids):,} fetched, scanning from {args.end_id:,}")
    elif fetched_ids:
        print(f"  Existing: {len(fetched_ids):,} articles (will skip)")

    # Step 1: Discover IDs via AJAX pagination + category pages
    print(f"\n{'='*60}")
    print("  Step 1: Discovering article IDs")
    print(f"{'='*60}")

    print("\n  AJAX pagination:")
    ajax_ids = discover_ids_ajax(session)

    print("\n  Category pages:")
    seed_ids = seed_ids_from_categories(session)

    known_ids = ajax_ids | seed_ids
    print(f"\n  Total discovered: {len(known_ids):,} unique IDs")

    if known_ids:
        latest = max(known_ids)
        if latest > args.end_id:
            args.end_id = latest + 100

    # Step 2: Fetch discovered articles first (guaranteed hits)
    new_known = known_ids - fetched_ids
    if new_known:
        print(f"\n{'='*60}")
        print(f"  Step 2: Fetching {len(new_known):,} discovered articles")
        print(f"{'='*60}")
        fetch_batch(session, sorted(new_known), output_dir, fetched_ids, max_workers,
                    label="[discovered] ")

    # Step 3: Scan full ID range for remaining articles
    print(f"\n{'='*60}")
    print("  Step 3: Scanning full ID range")
    print(f"{'='*60}")
    found = scan_all(args.start_id, args.end_id, output_dir, fetched_ids, max_workers)

    # Save final progress
    save_progress({
        "scanned_down_to": args.start_id,
        "found_count": len(fetched_ids)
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
    for cat in sorted(cat_counts):
        print(f"    {cat}: {cat_counts[cat]:,}")

    print(f"  Output: {output_dir}/articles.jsonl")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
