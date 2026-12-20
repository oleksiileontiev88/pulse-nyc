#!/usr/bin/env python3
"""Pulse NYC: раз в день собирает события Нью-Йорка в site/events.json.

Только стандартная библиотека, только бесплатные источники:
  1. NYC Parks — события в парках (в основном бесплатные, с координатами);
  2. NYC Open Data — разрешения на события и перекрытия улиц (координат нет,
     адрес превращается в точку через бесплатный Nominatim, результат кэшируется);
  3. Ticketmaster — концерты и спектакли, только если задан бесплатный ключ TICKETMASTER_KEY.
Источник не ответил — он пропускается, остальные работают.
"""
import json, os, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "events.json")
GEO = os.path.join(HERE, "geocache.json")
NY = ZoneInfo("America/New_York")
DAYS = 14
UA = "PulseNYC/1.0 (personal events map)"

# Типы разрешений, которые не интересны для прогулки
SKIP_TYPES = ("rigging", "construction", "sport - youth", "religious", "shooting", "sport - adult")
CATS = [  # (категория, ключевые слова)
    ("music", ("concert", "music", "jazz", "dj ", "band", "orchestra", "choir", "opera", "festival")),
    ("art", ("art", "museum", "gallery", "exhibit", "theater", "theatre", "film", "movie", "dance", "poetry", "book")),
    ("food", ("market", "farmers", "food", "taste", "dinner", "brunch", "beer", "wine", "greenmarket", "vendor")),
    ("family", ("kids", "family", "children", "storytime", "puppet", "toddler")),
    ("sport", ("run", "race", "marathon", "yoga", "fitness", "bike", "cycling", "walk", "hike", "tour", "kayak", "skate")),
]


def get_json(url, headers=None, tries=2):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception as e:  # noqa: BLE001
            print(f"  ! {url[:70]}…: {e}", file=sys.stderr)
            time.sleep(2)
    return None


def categorize(text, default="other"):
    t = (text or "").lower()
    for cat, words in CATS:
        if any(w in t for w in words):
            return cat
    return default


def clean(s, n=220):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = re.sub(r"&nbsp;|&#160;", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1].rsplit(" ", 1)[0] + "…"


def iso(d, t=""):
    """'2026-12-20' + '2:00 pm' / '14:00' -> '2026-12-20T14:00'"""
    d = (d or "")[:10]
    if not re.match(r"\d{4}-\d{2}-\d{2}$", d):
        return None
    m = re.match(r"\s*(\d{1,2}):?(\d{2})?\s*([ap]m)?", (t or "").lower())
    hh, mm = 0, 0
    if m:
        hh, mm = int(m.group(1)), int(m.group(2) or 0)
        if m.group(3) == "pm" and hh < 12:
            hh += 12
        if m.group(3) == "am" and hh == 12:
            hh = 0
    return f"{d}T{min(hh, 23):02d}:{min(mm, 59):02d}"


# ---------- 1. NYC Parks ----------
def parse_parks(rows):
    out = []
    for r in rows or []:
        coords = str(r.get("coordinates") or "").split(",")
        try:
            lat, lng = float(coords[0]), float(coords[1])
        except (ValueError, IndexError):
            lat = lng = None
        start = iso(r.get("startdate"), r.get("starttime"))
        if not start:
            continue
        end = iso(r.get("enddate") or r.get("startdate"), r.get("endtime"))
        title = clean(r.get("title"), 120)
        cats = f"{title} {r.get('categories', '')}"
        out.append({
            "id": "parks-" + str(r.get("guid") or r.get("link") or title)[-40:],
            "title": title, "cat": categorize(cats, "outdoor"),
            "start": start, "end": end,
            "place": clean(r.get("location") or r.get("parknames"), 80),
            "address": clean(r.get("parknames"), 80),
            "lat": lat, "lng": lng, "free": True, "price": "Бесплатно",
            "url": r.get("link") or "", "desc": clean(r.get("description")),
            "source": "NYC Parks", "closure": False,
        })
    return out


def fetch_parks():
    print("NYC Parks…")
    return parse_parks(get_json("https://www.nycgovparks.org/xml/events_300_rss.json"))


# ---------- 2. NYC Open Data: разрешения и перекрытия улиц ----------
def geocode(query, cache, budget):
    if query in cache:
        return cache[query]
    if budget[0] <= 0:
        return None
    budget[0] -= 1
    time.sleep(1.1)  # правило Nominatim: не чаще 1 запроса в секунду
    q = urllib.parse.urlencode({"q": query, "format": "json", "limit": 1, "countrycodes": "us",
                                "viewbox": "-74.3,40.95,-73.65,40.45", "bounded": 1})
    res = get_json("https://nominatim.openstreetmap.org/search?" + q, tries=1)
    cache[query] = [float(res[0]["lat"]), float(res[0]["lon"])] if res else None
    return cache[query]


def parse_permits(rows, cache, budget):
    out = []
    for r in rows or []:
        typ = (r.get("event_type") or "")
        if any(s in typ.lower() for s in SKIP_TYPES):
            continue
        start = (r.get("start_date_time") or "")[:16]
        if not start:
            continue
        loc = (r.get("event_location") or "").split(",")[0].strip()
        borough = r.get("event_borough") or ""
        if not loc:
            continue
        # «Central Park: Sheep Meadow» -> ищем «Central Park», «Broadway between…» -> «Broadway»
        main = re.split(r":| between | from | btwn ", loc, flags=re.I)[0].strip()
        pt = geocode(f"{main}, {borough}, New York", cache, budget)
        if not pt:
            continue
        closure = bool(r.get("street_closure_type")) and "none" not in str(r.get("street_closure_type")).lower()
        name = clean(r.get("event_name"), 120)
        out.append({
            "id": "nyc-" + str(r.get("event_id") or name) + start,
            "title": name or typ, "cat": "street" if closure else categorize(f"{name} {typ}", "other"),
            "start": start.replace(" ", "T"), "end": (r.get("end_date_time") or "")[:16].replace(" ", "T") or None,
            "place": clean(loc, 80), "address": f"{loc}, {borough}",
            "lat": pt[0], "lng": pt[1], "free": True, "price": "Бесплатно",
            "url": "", "desc": f"{typ}" + (f" · перекрытие: {r.get('street_closure_type')}" if closure else ""),
            "source": "NYC Open Data", "closure": closure,
        })
    return out


def fetch_permits(cache, budget):
    print("NYC Open Data…")
    now = datetime.now(NY)
    where = f"start_date_time between '{now:%Y-%m-%dT00:00:00}' and '{now + timedelta(days=DAYS):%Y-%m-%dT00:00:00}'"
    q = urllib.parse.urlencode({"$where": where, "$limit": 1500, "$order": "start_date_time"})
    return parse_permits(get_json("https://data.cityofnewyork.us/resource/tvpp-9vvx.json?" + q), cache, budget)


# ---------- 3. Ticketmaster (по желанию, ключ бесплатный) ----------
def parse_ticketmaster(data):
    out = []
    for e in ((data or {}).get("_embedded") or {}).get("events", []):
        try:
            v = e["_embedded"]["venues"][0]
            lat, lng = float(v["location"]["latitude"]), float(v["location"]["longitude"])
        except (KeyError, IndexError, ValueError, TypeError):
            continue
        s = e.get("dates", {}).get("start", {})
        start = iso(s.get("localDate"), (s.get("localTime") or "")[:5])
        if not start:
            continue
        pr = (e.get("priceRanges") or [{}])[0]
        price = f"от ${pr['min']:.0f}" if pr.get("min") else "Платно"
        cls = " ".join(c.get("segment", {}).get("name", "") for c in e.get("classifications", []))
        out.append({
            "id": "tm-" + e.get("id", ""), "title": clean(e.get("name"), 120),
            "cat": categorize(cls + " " + e.get("name", ""), "music"), "start": start, "end": None,
            "place": v.get("name", ""), "address": (v.get("address") or {}).get("line1", ""),
            "lat": lat, "lng": lng, "free": False, "price": price,
            "url": e.get("url", ""), "desc": clean(cls), "source": "Ticketmaster", "closure": False,
        })
    return out


def fetch_ticketmaster():
    key = os.environ.get("TICKETMASTER_KEY")
    if not key:
        print("Ticketmaster: ключа нет, пропуск")
        return []
    print("Ticketmaster…")
    now = datetime.now(timezone.utc)
    q = urllib.parse.urlencode({
        "apikey": key, "latlong": "40.7306,-73.9866", "radius": 20, "unit": "miles", "size": 200,
        "sort": "date,asc", "startDateTime": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "endDateTime": (now + timedelta(days=DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")})
    return parse_ticketmaster(get_json("https://app.ticketmaster.com/discovery/v2/events.json?" + q))


def dedupe(events):
    seen, out = set(), []
    for e in events:
        k = (re.sub(r"\W+", "", e["title"].lower())[:40], e["start"][:10])
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out


def main():
    cache = json.load(open(GEO)) if os.path.exists(GEO) else {}
    budget = [80]  # новых адресов за запуск
    events = fetch_parks() + fetch_permits(cache, budget) + fetch_ticketmaster()
    json.dump(cache, open(GEO, "w"), ensure_ascii=False, indent=0)
    now = datetime.now(NY).replace(tzinfo=None)
    lo, hi = now.strftime("%Y-%m-%dT00:00"), (now + timedelta(days=DAYS)).strftime("%Y-%m-%dT23:59")
    events = [e for e in dedupe(events) if e["lat"] is not None and lo <= e["start"] <= hi
              or (e["lat"] is not None and e["end"] and e["start"] < lo <= e["end"])]
    events.sort(key=lambda e: e["start"])
    if not events:
        print("Ни один источник не дал событий — старый файл не трогаю.")
        return 1
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({"updated": now.strftime("%Y-%m-%d %H:%M"), "demo": False, "events": events},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"Готово: {len(events)} событий")
    return 0


if __name__ == "__main__":
    sys.exit(main())
