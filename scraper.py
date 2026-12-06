"""IPO scraper -> docs/ipos.json (read by index.html)

Run:  python scraper.py           normal run
      python scraper.py --debug   also print the columns of every table it reads

Sources (switch them in the two lists below):
  investorgain : IPO list, GMP, overall subscription, category split
  ipowatch     : IPO slugs, GMP, price band, (fallback) category split

Needs: pip install requests pandas lxml beautifulsoup4 html5lib
"""
import re, sys, json, time, datetime as dt
from io import StringIO
from pathlib import Path
import requests, pandas as pd
from bs4 import BeautifulSoup

OUT = Path("docs/ipos.json")
DEBUG = "--debug" in sys.argv
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
TODAY = dt.datetime.now(IST).date()   # GitHub runners are UTC; statuses must follow IST
GMP_SOURCES = ["investorgain", "ipowatch"]      # remove one to turn it off
SUBS_SOURCES = ["investorgain", "ipowatch"]     # category split (QIB/NII/RII), best effort

URL_IG_LIST = "https://www.investorgain.com/report/live-ipo-gmp/331/ipo/"
URL_IG_SUBS = "https://www.investorgain.com/report/ipo-subscription-live/333/"
URL_IW_INDEX = "https://ipowatch.in/ipo-grey-market-premium-latest-ipo-gmp/"
URL_IW_ALL = "https://ipowatch.in/all-ipo/"
URL_IW_GMP = "https://ipowatch.in/{slug}-gmp/"
URL_IW_SUBS = "https://ipowatch.in/{slug}-subscription-status/"
HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
       "Accept-Language": "en-IN,en;q=0.9"}
RS = "\u20b9"

SESSION = requests.Session()
SESSION.headers.update(HDR)

# words that mean the same company across sites
STOP = {"ipo", "ltd", "limited", "pvt", "private", "india", "co", "company", "the", "and"}

# ---------- helpers ----------

def get(url):
    time.sleep(1.5)  # be polite
    for n in range(3):
        try:
            r = SESSION.get(url, timeout=30)
            r.raise_for_status()
            return r.text
        except Exception:
            if n == 2:
                raise
            time.sleep(3 * (n + 1))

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

# ordered header patterns: plain 'nii' must never match the 'bNII'/'sNII' columns
COL_PATTERNS = {
    "name":  [r"ipo name", r"^company", r"^name", r"company name"],
    "qib":   [r"^qib", r"qualified", r"institutional"],
    "snii":  [r"^s[\s\-_]?nii", r"shni", r"small"],
    "bnii":  [r"^b[\s\-_]?nii", r"bhni", r"big"],
    "nii":   [r"^nii", r"^hni", r"non[\s\-_]?inst"],
    "rii":   [r"retail", r"^rii", r"individual"],
    "emp":   [r"employ", r"^emp"],
    "total": [r"^total"],
}

def find_col(d, cat):
    """Column for a category. Anchored patterns beat loose substrings, so the
    'nii' lookup can no longer land on 'bNII' just because it comes first."""
    for pat in COL_PATTERNS.get(cat, [cat]):
        for c in d.columns:
            if re.search(pat, str(c).strip().lower()):
                return c
    return None

def key(s):
    """Loose company key. The same IPO is named differently on every site:
    'Tmc Transformers (India)' / 'Tmc Transformers', 'Gujarat Victory Forging' /
    'Gujarat Victory Forgings'. Drop the legal suffixes so they line up."""
    s = re.sub(r"\(.*?\)", " ", str(s))
    s = re.sub(r"[^a-z0-9]+", " ", s.lower())
    return "".join(w for w in s.split() if w not in STOP)

def signed_rupee(text):
    """First rupee amount with its sign: '₹-5', '-₹5', '−₹5' -> -5.0; '₹229' -> 229.0"""
    m = re.search(r"([-\u2212\u2013])?\s*" + RS + r"\s*([-\u2212\u2013])?\s*(\d[\d,]*\.?\d*)", str(text))
    if not m:
        return None
    v = float(m.group(3).replace(",", ""))
    return -v if (m.group(1) or m.group(2)) else v

def num(x):
    if x is None:
        return None
    m = re.search(r"-?\d[\d,]*\.?\d*", str(x).replace(RS, ""))
    return float(m.group().replace(",", "")) if m else None

def parse_band(text):
    """'₹611.00 - ₹642.00' -> [611.0, 642.0];  '₹81.00' -> [81.0, 81.0]"""
    vals = [float(x.replace(",", "")) for x in
            re.findall(r"\d[\d,]*(?:\.\d+)?", str(text).replace(RS, ""))]
    if len(vals) >= 2:
        lo, hi = vals[0], vals[1]
        return [min(lo, hi), max(lo, hi)]
    return [vals[0], vals[0]] if vals else None

def dm(s):
    """'10-Dec' -> date (year inferred around today)"""
    m = re.search(r"(\d{1,2})-([A-Za-z]{3})", str(s))
    if not m:
        return None
    try:
        d = dt.datetime.strptime(f"{m.group(1)} {m.group(2)} {TODAY.year}", "%d %b %Y").date()
    except ValueError:
        return None
    if d < TODAY - dt.timedelta(days=180):
        d = d.replace(year=d.year + 1)
    elif d > TODAY + dt.timedelta(days=180):
        d = d.replace(year=d.year - 1)
    return d

# ---------- Investorgain: list + GMP + overall subscription ----------

def parse_investorgain(html):
    tb = BeautifulSoup(html, "lxml").find("table")
    out = []
    if tb is None:
        return out
    for tr in tb.find_all("tr"):
        try:
            td = tr.find_all("td")
            a = td[0].find("a") if td else None
            if len(td) < 11 or not a:
                continue
            name = a.get_text(" ", strip=True)
            rest = re.sub(r"\s+", " ", td[0].get_text(" ", strip=True).replace(name, "", 1)).upper()
            if re.search(r"\bSME\b", rest):
                continue                                   # mainboard only
            m = re.search(r"/gmp/([^/]+)/(\d+)", a.get("href", ""))
            slug = m.group(1) if m else re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") + "-ipo"
            o, c, ls = (dm(td[k].get_text(" ", strip=True)) for k in (7, 8, 10))
            if not (o and c):
                continue
            g = signed_rupee(td[1].get_text("", strip=True))
            s = re.search(r"([\d.]+)\s*x", td[3].get_text("", strip=True))
            price = num(td[4].get_text(strip=True)) or 0
            out.append(dict(
                name=name, slug=slug, open=str(o), close=str(c), listing=str(ls) if ls else None,
                band=[price, price], lot=int(num(td[6].get_text(strip=True)) or 0),
                size=num(td[5].get_text(strip=True)) or 0,
                status="upcoming" if TODAY < o else "open" if TODAY <= c else "closed",
                gmp={"investorgain": g} if g is not None else {},
                subs={"total": float(s.group(1))} if s else None))
        except Exception as e:                            # one bad row must not kill the run
            if DEBUG:
                print("  ig row skipped ->", str(e)[:60])
    return out

# ---------- category subscription ----------

def label_map(label):
    l = str(label).strip().lower()
    if "total" in l: return "total"
    if "qib" in l or "qualified" in l: return "qib"
    if "employee" in l: return "emp"
    if "bnii" in l or "b-nii" in l or "b hni" in l or "bhni" in l: return "bnii"
    if "snii" in l or "s-nii" in l or "s hni" in l or "shni" in l: return "snii"
    if "nii" in l or "hni" in l or "non-inst" in l or "non inst" in l: return "nii"
    if "retail" in l or "rii" in l: return "rii"
    return None

def match_row(name, rows):
    """Exact key first, then prefix (Forging ~ Forgings)."""
    k = key(name)
    if not k:
        return None
    if k in rows:
        return rows[k]
    cands = [(abs(len(kk) - len(k)), v) for kk, v in rows.items()
             if min(len(k), len(kk)) >= 6 and (kk.startswith(k) or k.startswith(kk))]
    if not cands:
        return None
    cands.sort(key=lambda t: t[0])
    return cands[0][1]

def subs_investorgain(ipos):
    d = find_table(tables(get(URL_IG_SUBS)), ["qib"])
    nm = find_col(d, "name") or d.columns[0]
    cats = {c: find_col(d, c) for c in ("qib", "snii", "bnii", "nii", "rii", "emp", "total")}
    rows = {key(r[nm]): r for _, r in d.iterrows()}
    for i in ipos:
        r = match_row(i["name"], rows)
        if r is None:
            continue
        for cat, c in cats.items():
            if c is None:
                continue
            v = num(r[c])
            if v is not None:
                i["subs"] = {**(i.get("subs") or {}), cat: v}

def subs_ipowatch(ipos, index):
    for i in ipos:
        if i.get("status") == "upcoming":
            continue                                   # not open yet: no bids to read
        if "qib" in (i.get("subs") or {}):
            continue                                   # fallback only: skip if already filled
        rec = match_index(i["name"], index)
        if not rec:
            continue
        try:
            html = get(URL_IW_SUBS.format(slug=rec["slug"]))
        except Exception as e:
            print("  ipowatch subs", i["name"], "->", str(e)[:70])
            continue
        try:
            dfs = tables(html)
        except Exception:
            continue
        for t in dfs:
            if "subscription" not in " ".join(str(c) for c in t.columns).lower():
                continue
            got = {}
            for _, r in t.iterrows():
                cat = label_map(str(r.iloc[0]))
                if not cat or cat in got:
                    continue
                x = None
                for cell in r.iloc[1:]:                 # the multiple lives in the 'x' cell
                    if re.search(r"\d\s*x\b", str(cell), re.I):
                        x = num(cell)
                        break
                if x is None:
                    x = num(r.iloc[1])
                if x is not None:
                    got[cat] = x
            if got:
                i["subs"] = {**(i.get("subs") or {}), **got}
                break

# ---------- IPOWatch: slugs, GMP, price band ----------

def index_header(tb):
    """role -> column index for the IPOWatch GMP table, {} for any other table."""
    for tr in tb.find_all("tr"):
        cells = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
        low = [c.lower() for c in cells]
        if not any("gmp" in c for c in low):
            continue
        if not any("price band" in c or c.strip() == "band" for c in low):
            continue
        h = {}
        for n, c in enumerate(low):
            if "price band" in c or c.strip() == "band":
                h["band"] = n
            elif "gmp" in c and "trend" not in c:
                h["gmp"] = n
            elif "last updated" in c:
                h["updated"] = n
            elif "ipo name" in c or c.strip() == "name":
                h["name"] = n
        return h
    return {}

def detail_rows(tb):
    """(row, link, slug) for every row linking to an IPO detail page."""
    for tr in tb.find_all("tr"):
        a = tr.find("a", href=True)
        if not a:
            continue
        m = re.search(r"/([^/]+)-ipo-details/?$", a["href"])
        if not m:
            continue
        yield tr, a, m.group(1)

def ipowatch_index():
    """slug -> record, harvested from IPOWatch's own pages.

    The slugs must come from IPOWatch, never from Investorgain: the two sites
    name the same company differently ('tmc-transformers-india-ipo' vs
    'tmc-transformers-ipo', 'gujarat-victory-forging-ipo' vs
    'gujarat-victory-forgings-ipo'), and a wrong slug silently 404s."""
    out = {}

    def put(slug, name, gmp=None, band=None, updated=None):
        if not slug:
            return
        rec = out.setdefault(slug, {"slug": slug, "name": name or slug.replace("-", " "),
                                    "gmp": None, "band": None, "updated": None, "keys": set()})
        for candidate in (name, slug.replace("-", " ")):
            kk = key(candidate)
            if kk:
                rec["keys"].add(kk)
        if name:
            rec["name"] = name
        if rec["gmp"] is None and gmp is not None:
            rec["gmp"] = gmp
        if rec["band"] is None and band:
            rec["band"] = band
        if rec["updated"] is None and updated:
            rec["updated"] = updated

    # --- 1. the GMP index table: slug + GMP + price band ---
    for page in (1, 2, 3):
        url = URL_IW_INDEX if page == 1 else f"{URL_IW_INDEX}?page={page}"
        try:
            html = get(url)
        except Exception as e:
            print(f"  ipowatch index p{page} -> {str(e)[:70]}")
            break
        soup = BeautifulSoup(html, "lxml")
        rows = 0
        for tb in soup.find_all("table"):
            hmap = index_header(tb)
            if not hmap:
                continue
            for tr, a, slug in detail_rows(tb):
                name = a.get_text(" ", strip=True)
                if not name or len(name) > 90:
                    continue
                cells = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
                gmp = num(cells[hmap["gmp"]]) if "gmp" in hmap and hmap["gmp"] < len(cells) else None
                band = parse_band(cells[hmap["band"]]) if "band" in hmap and hmap["band"] < len(cells) else None
                updated = cells[hmap["updated"]] if "updated" in hmap and hmap["updated"] < len(cells) else None
                put(slug, name, gmp, band, updated)
                rows += 1
        if DEBUG:
            print(f"  ipowatch index p{page}: {rows} rows")
        if rows == 0:
            break

    # --- 2. the all-IPO dashboard: every IPO on one page, as cards ---
    try:
        soup = BeautifulSoup(get(URL_IW_ALL), "lxml")
    except Exception as e:
        print("  ipowatch all-ipo ->", str(e)[:70])
        soup = None
    if soup:
        for a in soup.find_all("a", href=True):
            m = re.search(r"/([^/]+)-ipo-details/?$", a["href"])
            if not m:
                continue
            slug = m.group(1)
            box = a.find_parent(lambda t: t.name in ("div", "li", "article")
                                and "Price Band" in t.get_text(" ", strip=True))
            if box is None:
                continue
            txt = box.get_text(" ", strip=True)
            if len(txt) > 1500:               # grabbed the whole grid, not one card
                continue
            bm = re.search(r"Price Band\s*" + RS + r"?\s*([\d,.]+)\s*(?:-\s*" + RS + r"?\s*([\d,.]+))?", txt)
            gm = re.search(r"GMP\s*([-\u2212\u2013]?)\s*" + RS + r"?\s*([-\u2212\u2013]?)\s*(\d[\d,.]*)", txt)
            band = None
            if bm:
                lo = float(bm.group(1).replace(",", ""))
                hi = float(bm.group(2).replace(",", "")) if bm.group(2) else lo
                band = [min(lo, hi), max(lo, hi)]
            put(slug, None, ((-1 if (gm.group(1) or gm.group(2)) else 1) * num(gm.group(3))) if gm else None, band)
    return out

def match_index(name, index):
    """Best IPOWatch record for a company name (exact key wins, then prefix)."""
    if not index:
        return None
    k = key(name)
    if not k:
        return None
    exact = [r for r in index.values() if k in r["keys"]]
    if exact:
        return exact[0]
    cands = []
    for r in index.values():
        for kk in r["keys"]:
            if min(len(k), len(kk)) >= 6 and (kk.startswith(k) or k.startswith(kk)):
                cands.append((abs(len(kk) - len(k)), r))
                break
    if not cands:
        return None
    cands.sort(key=lambda t: t[0])
    return cands[0][1]

def trend_gmp(html):
    """Newest GMP from an IPOWatch 'Day-wise GMP Trend' table."""
    try:
        dfs = tables(html)
    except Exception:
        return None
    for d in dfs:
        cols = [str(c) for c in d.columns]
        if not any("trend" in c.lower() or "% change" in c.lower() for c in cols):
            continue
        gcol = next((c for c in d.columns
                     if "gmp" in str(c).lower() and "trend" not in str(c).lower()), None)
        if gcol is None or d.empty:
            continue
        v = num(d.iloc[0][gcol])
        if v is not None:
            return v
    return None

def gmp_ipowatch(ipos, index):
    for i in ipos:
        try:
            listing = dt.date.fromisoformat(i["listing"])
        except Exception:
            listing = TODAY
        if listing < TODAY:
            continue                       # already listed: keep the last known GMP
        rec = match_index(i["name"], index)
        if not rec:
            print("  ipowatch", i["name"], "-> no slug found in index")
            continue
        # index values first: a broken per-IPO page can no longer lose the band
        if rec["gmp"] is not None:
            i["gmp"]["ipowatch"] = rec["gmp"]
        if rec["band"] and len(rec["band"]) == 2 and rec["band"][0] > 0:
            i["band"] = list(rec["band"])
        try:
            html = get(URL_IW_GMP.format(slug=rec["slug"]))
        except Exception as e:
            print("  ipowatch gmp", i["name"], "->", str(e)[:70])
            continue
        v = trend_gmp(html)
        if v is not None:
            i["gmp"]["ipowatch"] = v
        b = re.search(r"Price Band\s*" + RS + r"\s*([\d,.]+)\s*-\s*" + RS + r"\s*([\d,.]+)",
                      BeautifulSoup(html, "lxml").get_text(" ", strip=True))
        if b:
            lo = float(b.group(1).replace(",", ""))
            hi = float(b.group(2).replace(",", ""))
            i["band"] = [min(lo, hi), max(lo, hi)]

# ---------- run ----------

def step(label, fn, *a):
    try:
        res = fn(*a)
        print("ok  ", label)
        return res
    except Exception as e:
        print("FAIL", label, "->", str(e)[:120])
        return None

def main():
    old_by_key = {}
    if OUT.exists():
        try:
            for i in json.loads(OUT.read_text(encoding="utf-8")).get("ipos", []):
                old_by_key.setdefault(key(i.get("name", "")), i)
        except Exception as e:
            print("old file unreadable ->", str(e)[:70])

    ipos = step("list (investorgain)", lambda: parse_investorgain(get(URL_IG_LIST)))
    if not ipos:
        sys.exit("no IPO list, keeping the old file")
    print(len(ipos), "mainboard IPOs")

    index = {}
    if "ipowatch" in GMP_SOURCES or "ipowatch" in SUBS_SOURCES:
        index = step("index (ipowatch)", ipowatch_index) or {}
        print("   ipowatch slugs:", len(index))

    if "ipowatch" in GMP_SOURCES:
        step("gmp (ipowatch)", gmp_ipowatch, ipos, index)
    if "investorgain" in SUBS_SOURCES:
        step("subs (investorgain)", subs_investorgain, ipos)
    if "ipowatch" in SUBS_SOURCES:
        step("subs (ipowatch)", subs_ipowatch, ipos, index)

    for i in ipos:                                   # keep last good values
        prev = old_by_key.get(key(i["name"]), {}) or {}
        g = {**(prev.get("gmp") or {}), **(i.get("gmp") or {})}
        if "investorgain" not in GMP_SOURCES:
            g.pop("investorgain", None)
        if "ipowatch" not in GMP_SOURCES:
            g.pop("ipowatch", None)
        i["gmp"] = g
        s = {**(prev.get("subs") or {}), **(i.get("subs") or {})}
        i["subs"] = s or None
        # price band: keep the old band only when this run could not improve it
        # (IG gives a single price, so the band collapses to [x, x] by default)
        pb = prev.get("band") or []
        if (i["band"] and len(i["band"]) == 2 and i["band"][0] == i["band"][1]
                and len(pb) == 2 and pb[0] and pb[1] and pb[0] <= i["band"][0] <= pb[1]):
            i["band"] = list(pb)
        # unknown values are null, not 0
        i["lot"] = i["lot"] or None
        i["size"] = i["size"] or None

    order = {"open": 0, "upcoming": 1, "closed": 2}
    ipos.sort(key=lambda i: (order[i["status"]], i["open"]))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST")
    OUT.write_text(json.dumps({"updated": stamp, "ipos": ipos}, indent=1, ensure_ascii=False), encoding="utf-8")
    print("wrote", OUT, len(ipos), "IPOs")

if __name__ == "__main__":
    main()