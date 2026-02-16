"""
KBN News (Khmer Breaking News) Scraper
Scrapes articles from kbn.news via the Wayback Machine (live site blocked by Cloudflare).

~28K archived articles. Uses Wayback Machine CDX API for URL discovery,
then fetches cached pages and extracts content from JSON-LD + HTML.

Usage:
    python scrape_kbn.py                    # Scrape all articles
    python scrape_kbn.py --test             # Quick test (first 50 articles)
    python scrape_kbn.py --resume           # Resume interrupted scrape
    python scrape_kbn.py --workers 10       # Use 10 concurrent fetchers

Output:
    kbn_data/
        articles.jsonl              - All articles (one JSON per line)
        by_category/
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
from bs4 import BeautifulSoup

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── Config ──────────────────────────────────────────────────────
OUTPUT_DIR = "kbn_data"
WAYBACK_CDX = "https://web.archive.org/cdx/search/cdx"
WAYBACK_WEB = "https://web.archive.org/web"
DEFAULT_WORKERS = 5
REQUEST_TIMEOUT = 30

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
        pool_connections=20,
        pool_maxsize=20,
    )
    s.mount("https://", adapter)
    s.mount("http://", adapter)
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


def write_article(article, output_dir):
    with write_lock:
        with open(
            os.path.join(output_dir, "articles.jsonl"), "a", encoding="utf-8"
        ) as f:
            f.write(json.dumps(article, ensure_ascii=False) + "\n")

        cat = article.get("category_slug") or "unknown"
        cat_dir = os.path.join(output_dir, "by_category")
        with open(
            os.path.join(cat_dir, f"{cat}.jsonl"), "a", encoding="utf-8"
        ) as f:
            f.write(json.dumps(article, ensure_ascii=False) + "\n")


# ── Discover article URLs from Wayback CDX ────────────────────
def discover_urls(session):
    """Get all unique kbn.news article URLs from Wayback Machine CDX API."""
    print("  Querying Wayback Machine CDX API...")
    r = session.get(WAYBACK_CDX, params={
        "url": "kbn.news/archives/*",
        "output": "json",
        "fl": "timestamp,original",
        "filter": ["statuscode:200", "mimetype:text/html"],
        "collapse": "urlkey",
        "limit": 200000,
    }, timeout=120)
    r.raise_for_status()

    data = r.json()
    if not data or len(data) < 2:
        return []

    # Skip header row
    results = []
    seen_ids = set()
    for row in data[1:]:
        timestamp, url = row[0], row[1]
        m = re.search(r"/archives/(\d+)$", url)
        if m:
            article_id = int(m.group(1))
            if article_id not in seen_ids:
                seen_ids.add(article_id)
                results.append((article_id, timestamp, url))

    results.sort(key=lambda x: x[0], reverse=True)  # newest first
    return results


# ── Fetch and parse one article ───────────────────────────────
def fetch_article(session, article_id, timestamp, url):
    """Fetch one article from Wayback Machine and extract content."""
    wayback_url = f"{WAYBACK_WEB}/{timestamp}/{url}"
    try:
        r = session.get(wayback_url, timeout=REQUEST_TIMEOUT)
        if r.status_code != 200:
            return None
    except Exception:
        return None

    soup = BeautifulSoup(r.text, "html.parser")

    # Extract from JSON-LD first (most reliable)
    headline = ""
    date_published = ""
    author = ""
    section = ""

    for script in soup.find_all("script", {"type": "application/ld+json"}):
        if not script.string or "Article" not in script.string:
            continue
        try:
            ld = json.loads(script.string)
            if "@graph" in ld:
                for item in ld["@graph"]:
                    if item.get("@type") == "Article":
                        ld = item
                        break
            if ld.get("@type") == "Article" or "headline" in ld:
                headline = strip_html(ld.get("headline", ""))
                date_published = ld.get("datePublished", "")
                author_data = ld.get("author", {})
                if isinstance(author_data, dict):
                    author = author_data.get("name", "")
                elif isinstance(author_data, list) and author_data:
                    author = author_data[0].get("name", "")
                sections = ld.get("articleSection", [])
                if isinstance(sections, str):
                    # Can be comma-separated like "Featured,ព័ត៌មានជាតិ"
                    sections = [s.strip() for s in sections.split(",")]
                if isinstance(sections, list):
                    for s in sections:
                        if s.lower() != "featured":
                            section = s
                            break
                    if not section and sections:
                        section = sections[0]
        except (json.JSONDecodeError, KeyError, TypeError):
            continue

    # Fallback: title from H1
    if not headline:
        h1 = soup.find("h1", class_="entry-title") or soup.find("h1")
        if h1:
            headline = h1.get_text().strip()

    if not headline:
        return None

    # Fallback: category from HTML breadcrumb/tags
    if not section:
        cat_links = soup.find_all("a", {"rel": "category tag"})
        for cl in cat_links:
            cat_text = cl.get_text().strip()
            if cat_text.lower() != "featured" and cat_text:
                section = cat_text
                break

    # Fallback: date from HTML <time> tag
    if not date_published:
        time_el = soup.find("time", {"datetime": True})
        if time_el:
            date_published = time_el.get("datetime", "")

    # Fallback: author from HTML
    if not author:
        author_el = soup.find("div", class_="td-post-author-name")
        if author_el:
            a_tag = author_el.find("a")
            author = a_tag.get_text().strip() if a_tag else author_el.get_text().strip()

    # Extract body text
    entry = soup.find("div", class_="td-post-content")
    if not entry:
        entry = soup.find("div", class_=re.compile(r"entry-content"))
    if not entry:
        return None

    # Remove ads, scripts, styles, related posts
    for tag in entry.find_all(["script", "style", "iframe", "ins"]):
        tag.decompose()
    for tag in entry.find_all("div", class_=re.compile(r"td-a-rec|adsbygoogle|sharedaddy|jp-relatedposts")):
        tag.decompose()

    paragraphs = []
    for p in entry.find_all("p"):
        text = p.get_text().strip()
        if text and len(text) > 5:
            paragraphs.append(text)

    body_text = "\n\n".join(paragraphs)
    if not body_text:
        # Fallback: get all text from entry
        body_text = strip_html(str(entry))

    if not body_text or len(body_text) < 20:
        return None

    # Use category name as slug (Khmer text doesn't slugify well)
    cat_slug = section.strip() if section.strip() else "unknown"

    return {
        "id": article_id,
        "title": headline,
        "text": body_text,
        "category": section,
        "category_slug": cat_slug,
        "author": author,
        "date": date_published,
        "url": f"https://kbn.news/archives/{article_id}",
    }


# ── Main scraping loop ────────────────────────────────────────
def scrape_all(article_list, output_dir, fetched_ids, max_workers):
    session = make_session()
    total = len(article_list)
    fetched = len(fetched_ids)
    errors = 0
    start_time = time.time()
    done = 0

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        # Submit in batches to avoid memory issues
        batch_size = 200
        for batch_start in range(0, total, batch_size):
            batch = article_list[batch_start:batch_start + batch_size]
            futures = {}
            for article_id, timestamp, url in batch:
                if article_id in fetched_ids:
                    done += 1
                    continue
                f = executor.submit(fetch_article, session, article_id, timestamp, url)
                futures[f] = article_id

            for future in as_completed(futures):
                article_id = futures[future]
                done += 1
                try:
                    result = future.result()
                    if result:
                        write_article(result, output_dir)
                        fetched_ids.add(article_id)
                        fetched += 1
                    else:
                        errors += 1
                except Exception:
                    errors += 1

                elapsed = time.time() - start_time
                rate = done / elapsed if elapsed > 0 else 0
                remaining = total - done
                eta_min = (remaining / rate / 60) if rate > 0 else 0
                pct = done / total * 100
                print(
                    f"\r    Progress: {done:,}/{total:,} ({pct:.1f}%) "
                    f"| Saved: {fetched:,} "
                    f"| Errors: {errors:,} "
                    f"| {rate:.1f}/s "
                    f"| ETA: {eta_min:.0f}min     ",
                    end="", flush=True
                )

            # Save progress after each batch
            save_progress({
                "fetched": fetched,
                "done_count": done,
                "total": total,
            }, output_dir)

    print(f"\n\n  Done: {fetched:,} articles saved, {errors:,} errors")
    return fetched


# ── Main ───────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="KBN News Scraper (via Wayback Machine)")
    parser.add_argument("--resume", action="store_true",
                        help="Resume from previous progress")
    parser.add_argument("--test", action="store_true",
                        help="Quick test (first 50 articles)")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS,
                        help=f"Concurrent fetchers (default: {DEFAULT_WORKERS})")
    parser.add_argument("--output", type=str, default=OUTPUT_DIR,
                        help=f"Output directory (default: {OUTPUT_DIR})")
    args = parser.parse_args()

    output_dir = args.output
    os.makedirs(os.path.join(output_dir, "by_category"), exist_ok=True)

    print("=" * 60)
    print("  KBN News Scraper (via Wayback Machine)")
    print("=" * 60)
    print(f"  Workers: {args.workers}")
    print(f"  Output: {output_dir}/")
    if args.resume:
        print("  Mode: RESUME")
    if args.test:
        print("  Mode: TEST (50 articles)")

    # Load resume state
    fetched_ids = load_fetched_ids(output_dir) if args.resume else set()
    print(f"  Already fetched: {len(fetched_ids):,} articles")

    # Step 1: Discover URLs from Wayback CDX
    session = make_session()
    print(f"\n{'='*60}")
    print(f"  Step 1: Discover article URLs")
    print(f"{'='*60}\n")

    article_list = discover_urls(session)
    print(f"  Found {len(article_list):,} unique articles in Wayback Machine")
    if article_list:
        print(f"  ID range: {article_list[-1][0]:,} - {article_list[0][0]:,}")

    if not article_list:
        print("  No articles found!")
        return

    # Limit for test mode
    if args.test:
        article_list = article_list[:50]
        print(f"  Test mode: limited to {len(article_list)} articles")

    # Step 2: Fetch articles
    print(f"\n{'='*60}")
    print(f"  Step 2: Fetch articles")
    print(f"{'='*60}\n")

    start_time = time.time()
    fetched = scrape_all(article_list, output_dir, fetched_ids, args.workers)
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
