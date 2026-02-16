"""
Fresh News Scraper - Scrapes all articles from freshnews.com.kh

Brute-force ID scan approach:
  - All articles accessible via: https://freshnews.com.kh/localnews/{ID}-x
  - The category segment and timestamp are ignored by the server — only the numeric ID matters
  - A dummy suffix like "-x" is required (bare ID returns 404)
  - Invalid IDs return a homepage fallback (not 404), detected via missing JSON-LD
  - Valid article IDs range from ~19,000 to ~418,073 (~399K articles, Feb 2016 to present)

Usage:
    python scrape_freshnews.py                  # Full scrape
    python scrape_freshnews.py --resume         # Resume interrupted scrape
    python scrape_freshnews.py --test           # Test with small ID range (418000-418100)
    python scrape_freshnews.py --workers 30     # Use 30 concurrent threads

Output:
    freshnews_data/
        articles.jsonl              - All articles (one JSON per line)
        by_category/
            politics.jsonl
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
from bs4 import BeautifulSoup

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── Config ──────────────────────────────────────────────────────
BASE_URL = "https://freshnews.com.kh"
OUTPUT_DIR = "freshnews_data"
CONCURRENT_WORKERS = 50
BATCH_SIZE = 1000

ID_START = 19000
ID_END = 420000

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}

# ── Parsing (compiled once) ────────────────────────────────────
HTML_TAG_RE = re.compile(r'<[^>]+>')
WHITESPACE_RE = re.compile(r'\n{3,}')


def parse_article(html, article_id):
    """Extract article data from JSON-LD and HTML body."""
    soup = BeautifulSoup(html, "html.parser")

    # Find JSON-LD with @type: Article — only real articles have this
    jsonld = None
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string)
            if isinstance(data, dict) and data.get("@type") == "Article":
                jsonld = data
                break
            # Sometimes JSON-LD is wrapped in a list
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and item.get("@type") == "Article":
                        jsonld = item
                        break
                if jsonld:
                    break
        except (json.JSONDecodeError, TypeError):
            continue

    if not jsonld:
        return None

    # Extract title
    title = jsonld.get("headline", "").strip()
    if not title:
        title = jsonld.get("name", "").strip()

    # Extract date
    date = jsonld.get("datePublished", "")

    # Extract author
    author_data = jsonld.get("author")
    if isinstance(author_data, dict):
        author = author_data.get("name", "")
    elif isinstance(author_data, list) and author_data:
        author = author_data[0].get("name", "") if isinstance(author_data[0], dict) else str(author_data[0])
    elif isinstance(author_data, str):
        author = author_data
    else:
        author = ""

    # Extract body text from paragraphs
    text_parts = []
    # Try common article body selectors
    body_el = (
        soup.select_one("div.article-body") or
        soup.select_one("div.post-content") or
        soup.select_one("div.entry-content") or
        soup.select_one("article .content") or
        soup.select_one("div.detail-content") or
        soup.select_one("div.news-detail") or
        soup.select_one("article")
    )

    if body_el:
        for p in body_el.find_all(["p", "div"], recursive=True):
            # Skip nested divs that are containers, only get leaf text
            if p.name == "div" and p.find(["p", "div"]):
                continue
            t = p.get_text(separator=" ", strip=True)
            if t and len(t) > 10:
                text_parts.append(t)

    # Fallback: if no structured body found, get all paragraphs
    if not text_parts:
        for p in soup.find_all("p"):
            t = p.get_text(separator=" ", strip=True)
            if t and len(t) > 10:
                text_parts.append(t)

    text = "\n\n".join(text_parts).strip()
    if not text:
        return None

    # Extract category from breadcrumb or URL in the page
    category = ""
    breadcrumb = soup.select_one("ol.breadcrumb") or soup.select_one("nav.breadcrumb") or soup.select_one(".breadcrumb")
    if breadcrumb:
        items = breadcrumb.find_all("li")
        if len(items) >= 2:
            category = items[1].get_text(strip=True)

    # Fallback: try to get category from og:url or canonical link
    if not category:
        og_url = soup.find("meta", property="og:url")
        if og_url and og_url.get("content"):
            parts = og_url["content"].strip("/").split("/")
            # URL like freshnews.com.kh/localnews/... or freshnews.com.kh/sport/...
            if len(parts) >= 2:
                cat_candidate = parts[-2] if len(parts) > 1 else ""
                if cat_candidate and cat_candidate not in ("freshnews.com.kh", "m.freshnews.com.kh", "www.freshnews.com.kh"):
                    category = cat_candidate

    # Slugify category
    cat_slug = re.sub(r'[^\w\s-]', '', category.lower().strip())
    cat_slug = re.sub(r'[\s]+', '-', cat_slug) or "unknown"

    return {
        "id": article_id,
        "title": title,
        "text": text,
        "category": cat_slug,
        "author": author,
        "date": date,
        "url": f"{BASE_URL}/localnews/{article_id}-x",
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
    return {"last_scanned_id": ID_START - 1, "found_count": 0}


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
            cat = article.get("category") or "unknown"
            by_cat.setdefault(cat, []).append(article)
        for cat, cat_articles in by_cat.items():
            with open(
                os.path.join(cat_dir, f"{cat}.jsonl"), "a", encoding="utf-8"
            ) as f:
                for article in cat_articles:
                    f.write(json.dumps(article, ensure_ascii=False) + "\n")


# ── Fetch single article ──────────────────────────────────────
def fetch_one(session, article_id):
    """Fetch a single article by ID. Returns parsed dict or None."""
    try:
        url = f"{BASE_URL}/localnews/{article_id}-x"
        resp = session.get(url, timeout=15)
        if resp.status_code != 200:
            return None
        html = resp.text
        # Quick check: skip if no JSON-LD at all (homepage fallback)
        if '"@type"' not in html or '"Article"' not in html:
            return None
        return parse_article(html, article_id)
    except Exception:
        return None


# ── Scan full ID range ─────────────────────────────────────────
def scan_all(id_start, id_end, output_dir, fetched_ids, max_workers):
    """Scan full ID range for articles."""
    ids_to_scan = [aid for aid in range(id_start, id_end + 1) if aid not in fetched_ids]
    total = len(ids_to_scan)

    print(f"\n  ID range: {id_start:,} - {id_end:,}")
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
            print(
                f"\r    Scanned: {stats['checked']:,}/{total:,} ({pct:.1f}%) "
                f"| Found: {stats['found']:,} "
                f"| {rate:.0f} IDs/s "
                f"| ETA: {eta_min:.0f}min     ",
                end="", flush=True
            )

            # Save progress periodically
            if stats["checked"] % 5000 < BATCH_SIZE:
                progress = {
                    "last_scanned_id": batch[-1],
                    "found_count": stats["found"] + len(fetched_ids)
                }
                save_progress(progress, output_dir)

    print(f"\n\n  Scan complete: {stats['checked']:,} checked, {stats['found']:,} articles found")
    return stats["found"]


# ── Main ───────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Fresh News Scraper")
    parser.add_argument("--resume", action="store_true",
                        help="Resume from previous progress")
    parser.add_argument("--test", action="store_true",
                        help="Test mode: scan IDs 418000-418100 only")
    parser.add_argument("--workers", type=int, default=CONCURRENT_WORKERS,
                        help=f"Concurrent threads (default: {CONCURRENT_WORKERS})")
    parser.add_argument("--output", type=str, default=OUTPUT_DIR,
                        help=f"Output directory (default: {OUTPUT_DIR})")
    parser.add_argument("--start-id", type=int, default=ID_START)
    parser.add_argument("--end-id", type=int, default=ID_END)
    args = parser.parse_args()

    if args.test:
        args.start_id = 418000
        args.end_id = 418100
        print("  ** TEST MODE: scanning IDs 418000-418100 only **\n")

    max_workers = args.workers
    output_dir = args.output
    os.makedirs(os.path.join(output_dir, "by_category"), exist_ok=True)

    print("=" * 60)
    print("  Fresh News Scraper")
    print("=" * 60)
    print(f"  Workers: {max_workers}")
    print(f"  Output: {output_dir}/")
    print(f"  ID range: {args.start_id:,} - {args.end_id:,}")

    # Resume
    fetched_ids = set()
    id_start = args.start_id

    if args.resume:
        fetched_ids = load_fetched_ids(output_dir)
        progress = load_progress(output_dir)
        id_start = progress.get("last_scanned_id", args.start_id - 1) + 1
        print(f"  Resuming: {len(fetched_ids):,} already fetched, starting from ID {id_start:,}")

    # Scan full ID range
    print(f"\n{'='*60}")
    print("  Scanning ID range for articles")
    print(f"{'='*60}")
    scan_all(id_start, args.end_id, output_dir, fetched_ids, max_workers)

    # Save final progress
    save_progress({
        "last_scanned_id": args.end_id,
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
                        cat = json.loads(line).get("category") or "unknown"
                        cat_counts[cat] = cat_counts.get(cat, 0) + 1
                    except (json.JSONDecodeError, KeyError):
                        pass
    for cat in sorted(cat_counts):
        print(f"    {cat}: {cat_counts[cat]:,}")

    print(f"  Output: {output_dir}/articles.jsonl")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
