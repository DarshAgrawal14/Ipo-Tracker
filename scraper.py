"""IPO scraper -> docs/ipos.json (read by index.html)

Run:  python scraper.py           normal run
      python scraper.py --debug   also print the columns of every table it reads

Sources (switch them in the two lists below):
  investorgain : IPO list, GMP, overall + category subscription
  ipowatch     : slugs, GMP, price band, lot size, issue size, category subscription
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
URL_IW_INDEX = "https://ipowatch.in/ipo-grey-market-premium-latest-ipo-gmp/"
URL_IW_ALL = "https://ipowatch.in/all-ipo/"
URL_IW_DETAIL = "https://ipowatch.in/{slug}-ipo-details/"   # /{slug}-gmp/ and
                                                              # /{slug}-subscription-status/ are 404
HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
       "Accept-Language": "en-IN,en;q=0.9"}
RS = "\u20b9"

# anchored column patterns: a bare "nii" must never match "bnii"/"shni"
COL_PATTERNS = {
    "name":  [r"^name\b"],
    "gmp":   [r"^gmp\b"],
    "total": [r"^total\b", r"^overall\b"],
    "qib":   [r"^qib\b", r"qualified institutional"],
    "snii":  [r"^s-?hni\b", r"^shni\b", r"^s-?nii\b", r"^snii\b"],
    "bnii":  [r"^b-?hni\b", r"^bhni\b", r"^b-?nii\b", r"^bnii\b"],
    "nii":   [r"^nii\b", r"^hni\b"],
    "rii":   [r"^rii\b", r"retail"],
    "emp":   [r"^emp\b", r"employee"],
}

# ---------- helpers ----------

def get(url):
    time.sleep(1.5)  # be polite
    r = requests.get(url, headers=HDR, timeout=30)
    r.raise_for_status()
    return r.text

def tables(html):
    try:
        dfs = pd.read_html(StringIO(html))
    except Exception as e:
        if DEBUG:
            print("  read_html failed:", str(e)[:80])
        return []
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

def find_col(d, key):
    """anchored column lookup (positional/naive matching picks BHNI for 'nii')"""
    pats = COL_PATTERNS.get(key, [re.escape(key)])
    for c in d.columns:
        s = str(c).lower().strip()
        for p in pats:
            if re.search(p, s):
                return c
    return None

def norm(s):
    s = re.sub(r"\b(ipo|ltd|limited|pvt|private|india|corp|corporation|co|company)\b", " ", str(s).lower())
    return re.sub(r"[^a-z0-9]", "", s)

def num(x):
    m = re.search(r"-?\d[\d,]*\.?\d*", str(x).replace(RS, ""))
    return float(m.group().replace(",", "")) if m else None

def parse_band(txt):
    """'₹611.00 - ₹642.00' | '₹114' | 'TBA' -> (lo, hi) or None"""
    nums = re.findall(r"\d+(?:\.\d+)?", str(txt).replace(RS, "").replace(",", ""))
    if not nums:
        return None
    v = [float(x) for x in nums]
    return (v[0], v[0]) if len(v) == 1 else (v[0], v[1])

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

def cpl(a, b):
    """length of the common prefix of two normalised names"""
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n

def pick_row(rows, name):
    """match a row whose label carries extra text ('... IPO GMP:₹15 O')"""
    k = norm(name)
    if k in rows:
        return rows[k]
    best, bl = None, 0
    for kk, r in rows.items():
        n = cpl(k, kk)
        if n >= 6 and n > bl:
            best, bl = r, n
    return best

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
        s = re.search(r"([\d.]+)\s*x", td[3].get_text(" ", strip=True))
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
    if "qib" in l: return "qib"
    if "employee" in l or l.startswith("emp"): return "emp"
    if "retail" in l or re.search(r"\brii\b", l): return "rii"
    if "total" in l or "overall" in l: return "total"
    if "bnii" in l or "b-nii" in l or "bhni" in l or "b-hni" in l: return "bnii"
    if "snii" in l or "s-nii" in l or "shni" in l or "s-hni" in l: return "snii"
    if "nii" in l or "hni" in l: return "nii"
    return None

def subs_investorgain(ipos):
    d = find_table(tables(get(URL_IG_SUBS)), ["qib"])
    nm = find_col(d, "name") or d.columns[0]
    cats = {k: find_col(d, k) for k in ("qib", "snii", "bnii", "nii", "rii", "emp", "total")}
    rows = {}
    for _, r in d.iterrows():
        k = norm(str(r[nm]))
        if k:
            rows.setdefault(k, r)
    for i in ipos:
        r = pick_row(rows, i["name"])
        if r is None:
            continue
        for cat, c in cats.items():
            if c is None:
                continue
            v = num(r[c])
            if v is not None:
                i["subs"] = {**(i.get("subs") or {}), cat: v}

# ---------- IPOWatch: slugs, GMP, price band, lot, size, subscription ----------

def ipowatch_index():
    """slug -> {name, gmp, band, lot, sub} for every IPOWatch IPO we can see"""
    out = {}

    # 1) live GMP index table: IPO NAME | IPO GMP | TREND | PRICE BAND | ...
    try:
        soup = BeautifulSoup(get(URL_IW_INDEX), "lxml")
        for tb in soup.find_all("table"):
            rows = tb.find_all("tr")
            if not rows:
                continue
            head = [c.get_text(" ", strip=True).lower() for c in rows[0].find_all(["th", "td"])]
            if not any("ipo name" in h for h in head):
                continue
            c_name = next((n for n, h in enumerate(head) if "ipo name" in h), 0)
            c_gmp = next((n for n, h in enumerate(head) if "gmp" in h), None)
            c_band = next((n for n, h in enumerate(head) if "price band" in h), None)
            for tr in rows:
                tds = tr.find_all("td")
                if len(tds) <= c_name:
                    continue
                a = tds[c_name].find("a")
                if not a:
                    continue
                m = re.search(r"/([a-z0-9-]+)-ipo-details/?$", a.get("href", ""))
                if not m:
                    continue
                rec = out.setdefault(m.group(1), {})
                rec["name"] = a.get_text(" ", strip=True)
                if c_gmp is not None and c_gmp < len(tds):
                    rec["gmp"] = num(tds[c_gmp].get_text("", strip=True))
                if c_band is not None and c_band < len(tds):
                    rec["band"] = parse_band(tds[c_band].get_text(" ", strip=True))
    except Exception as e:
        print("ipowatch index ->", str(e)[:90])

    # 2) all-IPO dashboard: covers the IPOs that are not in the live table
    try:
        soup = BeautifulSoup(get(URL_IW_ALL), "lxml")
        for a in soup.find_all("a", href=True):
            m = re.search(r"([a-z0-9-]+)-ipo-details/?$", a["href"])
            if not m:
                continue
            rec = out.setdefault(m.group(1), {})
            txt = a.get_text(" ", strip=True)
            if not rec.get("name"):
                img = a.find("img")
                name = (img.get("alt") or "").strip() if img else ""
                if not name:
                    h = a.find(["h2", "h3", "h4"])
                    name = h.get_text(" ", strip=True) if h else ""
                if name:
                    rec["name"] = name
            if not rec.get("band"):
                mb = re.search(r"Price Band\s*" + RS + r"?\s*([\d,.]+)(?:\s*-\s*" + RS + r"?\s*([\d,.]+))?", txt)
                if mb:
                    rec["band"] = parse_band(mb.group(0))
            if not rec.get("lot"):
                ml = re.search(r"Min\.\s*Lot Size\s*([\d,]+)\s*shares", txt)
                if ml:
                    rec["lot"] = int(ml.group(1).replace(",", ""))
            if rec.get("sub") is None:
                ms = re.search(r"Subscription\s*([\d.]+)\s*x", txt)
                if ms:
                    rec["sub"] = float(ms.group(1))
            if rec.get("gmp") is None:
                mg = re.search(r"GMP\s*" + RS + r"\s*([\d,.]+)", txt)
                if mg:
                    rec["gmp"] = num(mg.group(1))
    except Exception as e:
        print("ipowatch all-ipo ->", str(e)[:90])

    for slug, rec in out.items():
        rec.setdefault("name", slug.replace("-", " "))
    return out

def iw_slug_for(name, iw):
    """best IPOWatch slug for an IPO name (the two sites name companies differently)"""
    k = norm(name)
    best, bl = None, 0
    for slug, rec in iw.items():
        n = cpl(k, norm(rec.get("name", "")))
        if n >= 6 and n > bl:
            best, bl = slug, n
    return best

def ipowatch_detail(slug):
    """one IPOWatch IPO page -> gmp, band, lot, size, subs"""
    html = get(URL_IW_DETAIL.format(slug=slug))
    soup = BeautifulSoup(html, "lxml")
    text = soup.get_text(" ", strip=True)
    rec = {"gmp": None, "band": None, "lot": None, "size": None, "subs": None}

    # price band / lot size / issue size from the "IPO Details" table
    for tb in soup.find_all("table"):
        for tr in tb.find_all("tr"):
            tds = tr.find_all(["td", "th"])
            if len(tds) < 2:
                continue
            label = tds[0].get_text(" ", strip=True).lower()
            val = tds[1].get_text(" ", strip=True)
            if label == "price band":
                rec["band"] = parse_band(val)
            elif label == "lot size":
                m = re.search(r"([\d,]+)", val)
                if m:
                    rec["lot"] = int(m.group(1).replace(",", "")) or None
            elif label in ("total issue size", "issue size", "fresh issue"):
                m = re.search(r"([\d,]+(?:\.\d+)?)\s*cr", val.lower())
                if m:
                    rec["size"] = float(m.group(1).replace(",", "")) or None

    # fallbacks from the headline block
    if not rec["band"]:
        m = re.search(r"Price Band\s*" + RS + r"\s*([\d,.]+)(?:\s*-\s*" + RS + r"\s*([\d,.]+))?", text)
        if m:
            rec["band"] = parse_band(m.group(0))
    if not rec["lot"]:
        m = re.search(r"Lot Size\s*([\d,]+)\s*Shares", text)
        if m:
            rec["lot"] = int(m.group(1).replace(",", "")) or None
    if not rec["size"]:
        m = re.search(r"Issue Size\s*(?:Approx\s*)?" + RS + r"?\s*([\d,.]+)\s*Cr", text)
        if m:
            rec["size"] = num(m.group(1))

    # GMP: newest row of the day-wise trend table, else the headline
    for d in tables(html):
        cols = " ".join(str(c).lower() for c in d.columns)
        if "gmp" in cols and "trend" in cols:
            c = find_col(d, "gmp")
            if c is not None and len(d):
                rec["gmp"] = num(d.iloc[0][c])
            break
    if rec["gmp"] is None:
        m = re.search(r"\bGMP\s*" + RS + r"\s*([\d,.]+)", text)
        if m:
            rec["gmp"] = num(m.group(1))

    # category subscription table: Category | Subscription (x) | ...
    for d in tables(html):
        cols = " ".join(str(c).lower() for c in d.columns)
        if "subscription" in cols and "category" in cols:
            got = {}
            for _, r in d.iterrows():
                cat = label_map(str(r.iloc[0]))
                if cat is None or cat in got:
                    continue
                x = num(r.iloc[1])
                if x is not None:
                    got[cat] = x
            rec["subs"] = got or None
            break
    return rec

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
        try:
            old = {norm(i["name"]): i for i in json.loads(OUT.read_text(encoding="utf-8")).get("ipos", [])}
        except Exception:
            old = {}

    ipos = step("list (investorgain)", lambda: parse_investorgain(get(URL_IG_LIST)))
    if not ipos:
        sys.exit("no IPO list, keeping the old file")
    print(len(ipos), "mainboard IPOs")

    if "investorgain" in SUBS_SOURCES:
        step("subs (investorgain)", subs_investorgain, ipos)

    iw = {}
    if "ipowatch" in GMP_SOURCES or "ipowatch" in SUBS_SOURCES:
        iw = step("ipowatch index", ipowatch_index) or {}
        print("  ipowatch slugs:", len(iw))

    for i in ipos:
        slug = iw_slug_for(i["name"], iw)
        if not slug:
            if DEBUG:
                print("  no ipowatch slug for", i["name"])
            continue
        try:
            d = ipowatch_detail(slug)
        except Exception as e:
            print("ipowatch", i["name"], "->", str(e)[:80])
            continue
        if d.get("gmp") is not None and "ipowatch" in GMP_SOURCES:
            i["gmp"]["ipowatch"] = d["gmp"]
        b = d.get("band")
        if b and b[0] and b[1] and b[1] >= b[0]:
            i["band"] = [b[0], b[1]]          # band first: a failed detail page can never collapse it
        if d.get("lot"):
            i["lot"] = d["lot"]
        if d.get("size"):
            i["size"] = d["size"]
        if d.get("subs") and "ipowatch" in SUBS_SOURCES:
            s = {**(i.get("subs") or {})}
            for k, v in d["subs"].items():
                s.setdefault(k, v)            # investorgain keeps priority
            i["subs"] = s

    for i in ipos:                                   # keep last good values
        prev = old.get(norm(i["name"]), {})
        i["gmp"] = {**(prev.get("gmp") or {}), **i["gmp"]}
        i["gmp"] = {k: v for k, v in i["gmp"].items() if k in GMP_SOURCES}
        i["subs"] = {**(prev.get("subs") or {}), **(i["subs"] or {})} or None
        b = i.get("band") or []
        pb = prev.get("band") or []
        if len(b) == 2 and len(pb) == 2 and b[0] == b[1] and pb[0] != pb[1] and pb[0] and pb[1] \
           and pb[0] <= b[1] <= pb[1]:
            i["band"] = [pb[0], pb[1]]        # single cap price -> keep the old real range
        if not i.get("band") or not i["band"][0] or not i["band"][1]:
            i["band"] = [None, None]
        if not i.get("lot"):
            i["lot"] = None
        if not i.get("size"):
            i["size"] = None

    order = {"open": 0, "upcoming": 1, "closed": 2}
    ipos.sort(key=lambda i: (order[i["status"]], i["open"]))
    OUT.parent.mkdir(exist_ok=True)
    stamp = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).strftime("%d %b %Y, %I:%M %p IST")
    OUT.write_text(json.dumps({"updated": stamp, "ipos": ipos}, indent=1, ensure_ascii=False), encoding="utf-8")
    print("wrote", OUT, len(ipos), "IPOs")

if __name__ == "__main__":
    main()
