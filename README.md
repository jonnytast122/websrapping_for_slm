# Khmer News Scraping for SLM

A collection of scrapers for Cambodian (Khmer) news websites. The scraped data is intended for training Small Language Models (SLM).

## Scrapers

| Script | Website | Method | Articles |
|--------|---------|--------|----------|
| `scrape_kampucheathmey.py` | [kampucheathmey.com](https://kampucheathmey.com) | WP REST API (per-category) | ~50K+ |
| `scrape_freshnews.py` | [freshnews.com.kh](https://freshnews.com.kh) | Brute-force ID scan + JSON-LD | ~300K+ |
| `scrape_sabay.py` | [news.sabay.com.kh](https://news.sabay.com.kh) | Brute-force ID scan (newest-first) | ~1.3M IDs |
| `scrape_dapnews.py` | [dap-news.com](https://dap-news.com) | WP REST API (per-category) | ~105K |
| `scrape_kohsantepheap.py` | [kohsantepheapdaily.com.kh](https://kohsantepheapdaily.com.kh) | Sitemap + HTML scraping | ~100K |
| `scrape_camnews.py` | [camnews.org](https://www.camnews.org) | WP REST API (global pagination) | ~86K |
| `scrape_nokorwat.py` | [nokorwatnews.com](http://nokorwatnews.com) | WP REST API (concurrent) | ~161K |
| `scrape_kbn.py` | [kbn.news](https://kbn.news) | Wayback Machine (Cloudflare blocked) | ~28K |
| `scrape_bayontv.py` | [bayontv.com.kh](https://bayontv.com.kh) | WP REST API (per-category) | ~14K |
| `khmerload/scrape_khmerload.py` | [khmerload.com](https://khmerload.com) | Custom | - |

## Requirements

```
pip install requests beautifulsoup4 lxml
```

## Usage

Each scraper supports the following flags:

```bash
python scrape_<site>.py              # Full scrape
python scrape_<site>.py --test       # Quick test (few pages)
python scrape_<site>.py --resume     # Resume interrupted scrape
```

Some scrapers also support `--workers` for concurrent fetching.

## Output

Each scraper writes to its own `<site>_data/` directory:

```
<site>_data/
    articles.jsonl          # All articles (one JSON per line)
    by_category/            # Articles split by category
        news.jsonl
        sport.jsonl
        ...
    progress.json           # Resume checkpoint
```

### Article format (JSONL)

```json
{
  "id": 12345,
  "title": "Article title in Khmer",
  "text": "Full article body text",
  "excerpt": "Short summary",
  "category_slug": "news",
  "category_name": "Category name in Khmer",
  "author": "Author name",
  "date": "2025-01-15T10:30:00",
  "url": "https://example.com/article/12345"
}
```

## Scraping Methods

- **WP REST API** - Uses WordPress `/wp-json/wp/v2/posts` endpoint with pagination. Most reliable and fastest.
- **Brute-force ID scan** - Scans sequential article IDs for sites without API. Slower due to many 404s.
- **Sitemap + HTML** - Discovers URLs via XML sitemaps, then scrapes HTML. Used when REST API is blocked.
- **Wayback Machine** - Fetches archived pages from web.archive.org. Used when the live site is behind Cloudflare.
