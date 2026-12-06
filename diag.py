"""Run: python diag.py  -> shows what each subscription page returns, so I can wire up QIB/NII/RII."""
import re, requests
from io import StringIO
import pandas as pd
from bs4 import BeautifulSoup

PAGES = {
    "ig_subs": "https://www.investorgain.com/report/ipo-subscription-live/333/",
    "iw_subs": "https://ipowatch.in/encube-ethicals-ipo-subscription-status/",
    "cg_subs_one": "https://www.chittorgarh.com/ipo_subscription/encube-ethicals-ipo/3211/",
}
HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
       "Accept-Language": "en-IN,en;q=0.9"}
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 30)

for name, url in PAGES.items():
    print("=" * 70, "\n", name, url)
    try:
        r = requests.get(url, headers=HDR, timeout=30)
    except Exception as e:
        print("  request failed:", e); continue
    open(f"debug_{name}.html", "w", encoding="utf-8").write(r.text)
    soup = BeautifulSoup(r.text, "lxml")
    print("  status:", r.status_code, "| bytes:", len(r.text), "| title:", soup.title.get_text(strip=True) if soup.title else None)
    try:
        dfs = pd.read_html(StringIO(r.text))
    except Exception as e:
        print("  no tables:", e); continue
    for n, d in enumerate(dfs):
        print(f"  table {n} shape={d.shape} cols={[str(c) for c in d.columns]}")
        if re.search(r"qib", d.astype(str).to_string(), re.I):
            print(d.head(12).to_string()[:1500])
