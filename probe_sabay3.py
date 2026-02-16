import requests, re, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

# Binary search to find the boundaries of valid article IDs
def check_id(aid):
    try:
        r = requests.get(f"https://news.sabay.com.kh/article/{aid}", headers=H, timeout=10)
        return r.status_code == 200 and "current_post" in r.text
    except:
        return False

# We know 116130 and 1360000 exist. Let's find the full range.
print("=== Finding article ID range ===")

# Test blocks to find where articles start
print("\nSearching for lowest valid ID...")
for aid in [50000, 80000, 100000, 110000, 115000, 116000, 116100, 116110, 116120, 116125, 116128, 116130]:
    exists = check_id(aid)
    print(f"  {aid}: {'YES' if exists else 'no'}")
    time.sleep(0.2)

# Test more ranges to understand the distribution
print("\nChecking ID distribution across ranges...")
ranges_to_test = [
    (116000, 116200, 20),    # earliest range
    (200000, 200100, 20),
    (300000, 300100, 20),
    (500000, 500100, 20),
    (700000, 700100, 20),
    (900000, 900100, 20),
    (1000000, 1000100, 20),
    (1100000, 1100100, 20),
    (1200000, 1200100, 20),
    (1300000, 1300100, 20),
    (1350000, 1350100, 20),
    (1355000, 1355100, 20),
    (1360000, 1360100, 20),
    (1362000, 1362100, 20),
    (1362600, 1362700, 10),
]

for start, end, step in ranges_to_test:
    found = 0
    for aid in range(start, end, step):
        if check_id(aid):
            found += 1
        time.sleep(0.1)
    total_checked = len(range(start, end, step))
    print(f"  {start}-{end} (step {step}): {found}/{total_checked} found")

# Find the latest article ID
print("\nFinding latest article ID...")
for aid in range(1362700, 1362690, -1):
    if check_id(aid):
        print(f"  Latest: {aid}")
        break
    time.sleep(0.1)
