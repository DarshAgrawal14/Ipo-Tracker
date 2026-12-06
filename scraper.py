"""IPO scraper -> docs/ipos.json (read by index.html)

Run:  python scraper.py           normal run
      python scraper.py --debug   also print the columns of every table it reads

Sources (switch them in the two lists below):
  investorgain : IPO list, GMP and overall subscription (verified against the saved page)
  ipowatch     : GMP per IPO (verified) and QIB/NII/RII per IPO (NOT yet verified, see diag.py)
Needs: pip install requests pandas lxml beautifulsoup4 html5lib
"""
import re, sys, json, time, datetime as dt
from io import StringIO
from pathlib import Path
import requests, pandas as pd
from bs4 import BeautifulSoup

OUT = Path("docs/ipos.json")
DEBUG = "--debug" in sys.argv
TODAY = dt.date.today()
GMP_SOURCES = ["investorgain", "ipowatch"]      # remove one to turn it off
SUBS_SOURCES = ["investorgain", "ipowatch"]     # category split (QIB/NII/RII), best effort

URL_IG_LIST = "https://www.investorgain.com/report/live-ipo-gmp/331/ipo/"
URL_IG_SUBS = "https://www.investorgain.com/report/ipo-subscription-live/333/"
URL_IW_GMP = "https://ipowatch.in/{slug}-gmp/"
URL_IW_SUBS = "https://ipowatch.in/{slug}-subscription-status/"
HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
       "Accept-Language": "en-IN,en;q=0.9"}
RS = "\u20b9"

# ---------- helpers ----------
def get(url):
    time.sleep(1.5)  # be polite
    r = requests.get(url, headers=HDR, timeout=30)
    r.raise_for_status()
    return r.text

def tables(html):
    dfs = pd.read_html(StringIO(html))
    if DEBUG:
        for n, d in enumerate(dfs):
            print(f"  table {n}: {[str(c) for c in d.columns]}")
    return dfs

def find_table(dfs, keys):
    for d in dfs:
        cols = " ".join(str(c).lower() for c in d.columns)
        if all(k in cols for k in keys):
            return d
    raise ValueError(f"no table with columns containing {keys}")

def col(d, *keys):
    for c in d.columns:
        if any(k in str(c).lower() for k in keys):
            return c
    return None

def norm(s):
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(ipo|ltd|limited|pvt|private)\b", " ", str(s).lower()))

def num(x):
    m = re.search(r"-?\d[\d,]*\.?\d*", str(x).replace(RS, ""))
    return float(m.group().replace(",", "")) if m else None

def dm(s):
    """'10-Dec' -> date (year inferred around today)"""
    m = re.search(r"(\d{1,2})-([A-Za-z]{3})", s)
    if not m:
        return None
    d = dt.datetime.strptime(f"{m.group(1)} {m.group(2)} {TODAY.year}", "%d %b %Y").date()
    if d < TODAY - dt.timedelta(days=180):
        d = d.replace(year=d.year + 1)
    elif d > TODAY + dt.timedelta(days=180):
        d = d.replace(year=d.year - 1)
    return d

# ---------- Investorgain: list + GMP + overall subscription ----------
def parse_investorgain(html):
    tb = BeautifulSoup(html, "lxml").find("table")
    out = []
    for tr in tb.find_all("tr"):
        td = tr.find_all("td")
        a = td[0].find("a") if td else None
        if len(td) < 11 or not a:
            continue
        name = a.get_text(" ", strip=True)
        if "SME" in td[0].get_text("", strip=True).replace(name, "", 1):
            continue                                   # mainboard only
        m = re.search(r"/gmp/([^/]+)/(\d+)", a.get("href", ""))
        slug = m.group(1) if m else re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") + "-ipo"
        o, c, ls = (dm(td[k].get_text(" ", strip=True)) for k in (7, 8, 10))
        if not (o and c):
            continue
        g = re.search(RS + r"\s*(-?\d+(?:\.\d+)?)", td[1].get_text("", strip=True))
        s = re.search(r"([\d.]+)\s*x", td[3].get_text("", strip=True))
        price = num(td[4].get_text(strip=True)) or 0
        out.append(dict(
            name=name, slug=slug, open=str(o), close=str(c), listing=str(ls or c),
            band=[price, price], lot=int(num(td[6].get_text(strip=True)) or 0),
            size=num(td[5].get_text(strip=True)) or 0,
            status="upcoming" if TODAY < o else "open" if TODAY <= c else "closed",
            gmp={"investorgain": float(g.group(1))} if g else {},
            subs={"total": float(s.group(1))} if s else None))
    return out

# ---------- category subscription ----------
def label_map(label):
    l = label.lower()
    if "qib" in l or "qualified" in l: return "qib"
    if "employee" in l: return "emp"
    if "retail" in l or "rii" in l: return "rii"
    if "total" in l: return "total"
    if "bnii" in l or "b-nii" in l: return "bnii"
    if "snii" in l or "s-nii" in l: return "snii"
    if "nii" in l or "hni" in l or "non-inst" in l or "non inst" in l: return "nii"
    return None

def subs_investorgain(ipos):
    d = find_table(tables(get(URL_IG_SUBS)), ["qib"])
    nm = col(d, "name") or d.columns[0]
    cats = {k: col(d, k2) for k, k2 in (("qib", "qib"), ("nii", "nii"), ("rii", "rii"), ("snii", "shni"), ("bnii", "bhni"), ("emp", "employee"), ("total", "total"))}
    rows = {norm(r[nm]): r for _, r in d.iterrows()}
    for i in ipos:
        k = norm(i["name"])
        r = next((v for kk, v in rows.items() if kk.startswith(k)), None)
        if r is None:
            continue
        for cat, c in cats.items():
            v = num(r[c]) if c is not None else None
            if v is not None:
                i["subs"] = i.get("subs") or {}
                i["subs"][cat] = v

def subs_ipowatch(ipos):
    for i in ipos:
        if i["status"] == "upcoming" or "qib" in (i.get("subs") or {}):
            continue                                   # fallback only: skip if already filled
        try:
            html = get(URL_IW_SUBS.format(slug=i["slug"]))
            for t in tables(html):
                if "subscription" not in " ".join(map(str, t.columns)).lower():
                    continue
                got = {}
                for _, r in t.iterrows():
                    cat = label_map(str(r.iloc[0]))
                    x = num(r.iloc[1])                         # 'Subscription (x)' column
                    if cat and cat not in got and x is not None:
                        got[cat] = x
                if got:
                    i["subs"] = {**(i.get("subs") or {}), **got}
                    break
        except Exception as e:
            print("ipowatch subs", i["name"], "->", str(e)[:80])

# ---------- IPOWatch GMP ----------
def gmp_ipowatch(ipos):
    for i in ipos:
        if dt.date.fromisoformat(i["listing"]) < TODAY:
            continue
        try:
            html = get(URL_IW_GMP.format(slug=i["slug"]))
            d = find_table(tables(html), ["gmp", "trend"])
            v = num(d.iloc[0][col(d, "gmp")])
            if v is not None:
                i["gmp"]["ipowatch"] = v
            m = re.search(r"Price Band\s*" + RS + r"\s*([\d,.]+)\s*-\s*" + RS + r"\s*([\d,.]+)",
                          BeautifulSoup(html, "lxml").get_text(" ", strip=True))
            if m:
                i["band"] = [float(m.group(1).replace(",", "")), float(m.group(2).replace(",", ""))]
        except Exception as e:
            print("ipowatch gmp", i["name"], "->", str(e)[:80])

# ---------- run ----------
def step(label, fn, *a):
    try:
        res = fn(*a)
        print("ok  ", label)
        return res
    except Exception as e:
        print("FAIL", label, "->", str(e)[:120])

def main():
    old = {}
    if OUT.exists():
        old = {norm(i["name"]): i for i in json.loads(OUT.read_text(encoding="utf-8")).get("ipos", [])}
    ipos = step("list (investorgain)", lambda: parse_investorgain(get(URL_IG_LIST)))
    if not ipos:
        sys.exit("no IPO list, keeping the old file")
    print(len(ipos), "mainboard IPOs")
    if "investorgain" not in GMP_SOURCES:
        for i in ipos: i["gmp"].pop("investorgain", None)
    if "ipowatch" in GMP_SOURCES:
        step("gmp (ipowatch)", gmp_ipowatch, ipos)
    if "investorgain" in SUBS_SOURCES:
        step("subs (investorgain)", subs_investorgain, ipos)
    if "ipowatch" in SUBS_SOURCES:
        step("subs (ipowatch)", subs_ipowatch, ipos)
    for i in ipos:                                   # keep last good values
        prev = old.get(norm(i["name"]), {})
        i["gmp"] = {**(prev.get("gmp") or {}), **i["gmp"]}
        i["subs"] = {**(prev.get("subs") or {}), **(i["subs"] or {})} or None
    order = {"open": 0, "upcoming": 1, "closed": 2}
    ipos.sort(key=lambda i: (order[i["status"]], i["open"]))
    OUT.parent.mkdir(exist_ok=True)
    stamp = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).strftime("%d %b %Y, %I:%M %p IST")
    OUT.write_text(json.dumps({"updated": stamp, "ipos": ipos}, indent=1, ensure_ascii=False), encoding="utf-8")
    print("wrote", OUT, len(ipos), "IPOs")

if __name__ == "__main__":
    main()
