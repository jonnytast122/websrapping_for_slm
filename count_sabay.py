import requests, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})

def check_id(aid):
    try:
        r = session.get(f"https://news.sabay.com.kh/article/{aid}", timeout=10)
        return r.status_code == 200 and "current_post" in r.text
    except:
        return False

# Sample 100 IDs from each block of 10,000 across the full range
print("Sampling article density across ID range 116,000 - 1,363,000...\n")
print(f"{'Range':>20}  {'Sampled':>8}  {'Found':>6}  {'Density':>8}  {'Est. articles':>14}")
print("-" * 70)

total_estimated = 0
blocks = list(range(1, 1363000, 10000))

for block_start in blocks:
    block_end = min(block_start + 10000, 1363000)
    block_size = block_end - block_start

    # Sample 50 random IDs from this block (evenly spaced)
    step = block_size // 50
    if step < 1:
        step = 1
    sample_ids = list(range(block_start, block_end, step))[:50]

    found = 0
    with ThreadPoolExecutor(max_workers=15) as executor:
        futures = {executor.submit(check_id, aid): aid for aid in sample_ids}
        for f in as_completed(futures):
            if f.result():
                found += 1

    sampled = len(sample_ids)
    density = found / sampled if sampled > 0 else 0
    est = int(density * block_size)
    total_estimated += est

    if found > 0:
        print(f"{block_start:>8} - {block_end:>8}  {sampled:>8}  {found:>6}  {density:>7.1%}  {est:>14,}")

print("-" * 70)
print(f"{'TOTAL ESTIMATE':>45}  {total_estimated:>14,}")
print(f"\nNote: This is a statistical estimate based on sampling ~50 IDs per 10K block.")
