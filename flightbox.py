#!/usr/bin/env python3
"""
FlightBox - a FlightWall-style overhead flight display for a Raspberry Pi
with a 3.5" (480x320) touchscreen.

The screen is drawn as a simulated LED dot-matrix board (160x106 "LEDs"),
with a pixel font, per-airline colours, the airline's logo (from the logos/
folder, named by ICAO code e.g. logos/UAL.png) and a pixel-art icon for each
kind of aircraft (widebody, jet, turboprop, small plane, helicopter).

Data sources (free, no API key):
  - adsb.fi open data API  -> live aircraft positions (personal, non-commercial use, max 1 req/s)
  - adsbdb.com             -> airline + route (origin/destination) lookup
  - open-meteo.com         -> current temperature + conditions for the idle screens

Touch: tap the right half of the screen = next flight, left half = previous.
Esc (keyboard) quits.

Install:  sudo apt install python3-pygame python3-requests
Run:      python3 flightbox.py
"""
import collections
import datetime
import json
import math
import os
import threading
import time
import unicodedata

import pygame
import requests

# ============================ CONFIG ============================
HOME_LAT = 51.4700          # <- change to your latitude
HOME_LON = -0.4543          # <- change to your longitude
RADIUS_NM = 10              # search radius (nautical miles)
MIN_ALT_FT = 300            # ignore planes on/near the ground
MAX_ALT_FT = 45000
MAX_FLIGHTS = 6             # how many nearby flights to cycle through
POLL_SECONDS = 10           # how often to refresh data (keep >= 2)
ROTATE_SECONDS = 8          # auto-advance to next flight
SCREEN_W, SCREEN_H = 480, 320  # 3.5" screen; a 7" 800x480 uses LED_PITCH 4 (200x120 LEDs)
LED_PITCH = 3               # screen pixels per simulated LED (3 -> 160x106 LEDs)
PIXEL_ASPECT = 1.0          # screen pixel width / height. 7" 800x480 panels are ~1.076 (154x86 mm):
                            # pictures are then drawn that much narrower so they aren't stretched
                            # (text keeps its normal 5x7 font)
LED_ROUND_DOTS = False      # round the corners of big (pitch >= 4) LEDs; square keeps 1-LED
                            # details (eyes, stars) looking like dots instead of crosses
FULLSCREEN = True           # set False to test in a window on your PC
USE_METRIC = False          # False = ft / mph / mi, True = m / km/h / km
WEATHER = True              # temperature + weather icon on the idle screens (Open-Meteo)
WEATHER_URL = ("https://api.open-meteo.com/v1/forecast?latitude={lat:.1f}&longitude={lon:.1f}"
               "&current=temperature_2m,weather_code,is_day&temperature_unit={unit}")
WEATHER_POLL_SECONDS = 900  # Open-Meteo updates every 15 min
WEATHER_MAX_AGE = 3 * 3600  # hide the weather if it couldn't be refreshed for this long
CLOCK_24H = False
LOGO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logos")
LOGO_BOX = (40, 25)         # max logo size, in LEDs
MISSING_LOGO_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "missing_logos.json")
                            # flights seen per airline with no logo file ("" = don't log)
MISSING_LOGO_SAVE_SECONDS = 600
MAP_PAGE = True             # add a radar-map page after the flight cards
TRAIL_POINTS = 8            # how many past positions to draw behind each plane
IDLE_SCENE_SECONDS = 30     # with no planes nearby, switch idle animation this often
IDLE_IN_ROTATION = True     # also show an idle animation between the flight pages
IDLE_PAGE_SECONDS = 12      # how long that idle page stays up (next scene each time)
LONG_PRESS_SECONDS = 5      # holding the screen this long calls add-ons' long_press()
SLEEP_WAKE_SECONDS = 60     # while an add-on puts the screen to sleep, a tap wakes it this long
SLEEP_POPUPS_WAKE = False   # True: pop-ups light a sleeping screen up
BACKLIGHT_DIR = "auto"      # /sys/class/backlight/<name> to switch off when asleep ("" = never;
                            # "auto" = the first one). Without one, sleep is a black screen.

# Use the public feed, or point at your own receiver later, e.g.
# "http://localhost:8080/data/aircraft.json" (dump1090 / readsb / tar1090)
API_URL = "https://opendata.adsb.fi/api/v3/lat/{lat}/lon/{lon}/dist/{r}"
ROUTE_URL = "https://api.adsbdb.com/v0/callsign/{cs}"
ROUTE_CHECK = True          # hide adsbdb routes the plane can't be flying (see route_plausible)
# Flightradar24 cross-check (see FR24Routes). UNOFFICIAL: the feed behind FR24's live map,
# no key, not a supported API, may stop working any time. Off by default; turn it on in
# flightbox.local.json with "FR24_ROUTES": true if you accept that.
FR24_ROUTES = False
FR24_FEED_URL = ("https://data-cloud.flightradar24.com/zones/fcgi/feed.js"
                 "?bounds={n:.3f},{s:.3f},{w:.3f},{e:.3f}&faa=1&satellite=1&mlat=1&flarm=1"
                 "&adsb=1&gnd=0&air=1&vehicles=0&estimated=1&maxage=14400&gliders=0&stats=0")
FR24_MIN_SECONDS = 60        # never ask more often than this
FR24_BACKOFF_SECONDS = 900   # after a failure (blocked, format changed, offline)
FR24_KEEP_SECONDS = 3 * 3600  # remember a flight's route this long
FR24_MISS_SECONDS = 600      # a flight FR24 has no route for: don't ask again for this long
ROUTE_MAX_DETOUR = 0.15     # allowed detour via the plane's position, as a fraction of the route
ROUTE_MIN_DETOUR_MI = 70    # ...but always allow this much (short hops, circling, approaches)
# ================================================================

# Private / per-device settings (home location, add-on settings, ...) live in
# flightbox.local.json next to this file, which git ignores. Any UPPER_CASE
# setting can be overridden there, e.g. {"HOME_LAT": 37.77, "RADIUS_NM": 15}
LOCAL_CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "flightbox.local.json")
LOCAL_SETTINGS = {}
if os.path.isfile(LOCAL_CONFIG):
    with open(LOCAL_CONFIG) as _fh:
        LOCAL_SETTINGS = json.load(_fh)


def _apply_local_settings(warn=False):
    """Override UPPER_CASE settings from flightbox.local.json (runs again after add-ons load)."""
    g = globals()
    for k, v in LOCAL_SETTINGS.items():
        if k.isupper() and k in g:
            g[k] = tuple(v) if isinstance(g[k], tuple) else v
        elif warn:
            print(f"flightbox.local.json: ignoring unknown setting {k!r}")


_apply_local_settings()
if os.environ.get("FLIGHTBOX_SCREEN"):     # e.g. "800x480x4": test another screen size
    SCREEN_W, SCREEN_H, LED_PITCH = map(int, os.environ["FLIGHTBOX_SCREEN"].split("x"))

# LED grid size. Every screen lays itself out from GW x GH (160x106 on the 3.5" screen,
# 200x120 on the 7"), so positions are relative to these, not fixed numbers.
# With wide pixels (PIXEL_ASPECT > 1) pages are drawn on a wider canvas (GW columns, 215 on
# the 7") that LED.frame() squeezes onto the real GW_REAL columns (200), so pictures come out
# narrower and look right on the glass. Text, logos and plane sprites skip the squeeze: they go
# on a full-size top layer instead (see LED.text / LED.blit_top).
GW_REAL, GH = SCREEN_W // LED_PITCH, SCREEN_H // LED_PITCH
GW = round(GW_REAL * PIXEL_ASPECT) if PIXEL_ASPECT != 1.0 else GW_REAL
NARROW = GW != GW_REAL
DRAW_W = GW_REAL * LED_PITCH     # width the LEDs cover, centred on the screen


# The squeeze drops NARROW_DROP canvas columns, evenly spread; each is merged into the column
# on its left, keeping whichever pixel stands out more, so 1-LED lines and eyes survive.
NARROW_DROP = sorted({round((i + 0.5) * GW / (GW - GW_REAL)) for i in range(GW - GW_REAL)}) \
    if NARROW else []
_REAL_COL = [_x - sum(1 for d in NARROW_DROP if d <= _x) for _x in range(GW)]   # canvas -> glass


def real_x(x):
    """Canvas x -> column on the glass."""
    if not NARROW:
        return round(x)
    xi = int(round(x))
    if 0 <= xi < GW:
        return _REAL_COL[xi]
    return round(x * GW_REAL / GW)


def _drops(protect):
    """NARROW_DROP with any column inside a protected span (x0, x1) moved to the nearest free
    column outside all spans, so what's in them (a face) keeps its full-width drawing."""
    if not protect:
        return NARROW_DROP
    bad = lambda c: c < 1 or c >= GW or any(x0 <= c <= x1 for x0, x1 in protect)
    out = []
    for d in NARROW_DROP:
        if not bad(d):
            out.append(d)
    for d in NARROW_DROP:
        if bad(d):
            for k in range(1, GW):
                for c in (d - k, d + k):
                    if not bad(c) and all(abs(c - o) > 1 for o in out):
                        out.append(c)
                        break
                else:
                    continue
                break
    return sorted(out)


def squeeze(surf, protect=()):
    """The GW-column canvas onto GW_REAL columns (see NARROW_DROP). protect: canvas spans
    (x0, x1) left unsqueezed."""
    try:
        import numpy as np
    except ImportError:              # no numpy: plain nearest-neighbour squeeze
        return pygame.transform.scale(surf, (GW_REAL, GH))
    a = pygame.surfarray.array3d(surf).astype(np.int16)          # (GW, GH, 3)
    d = np.array(_drops(protect))
    k, left, right = d - 1, np.maximum(d - 2, 0), np.minimum(d + 1, GW - 1)
    ref = (a[left] + a[right]) // 2
    pick_d = np.abs(a[d] - ref).sum(-1) > np.abs(a[k] - ref).sum(-1)
    a[k] = np.where(pick_d[..., None], a[d], a[k])
    keep = np.setdiff1d(np.arange(GW), d)
    return pygame.surfarray.make_surface(a[keep].astype(np.uint8))


def cols(n):
    """n columns on the glass, in canvas columns: for gaps next to text, which isn't squeezed."""
    return round(n * GW / GW_REAL)


_narrowed = {}
_drop_sets = {}


def narrow_img(img, key=None, group=None, drop=None):
    """img squeezed by GW_REAL/GW, dropping the columns that differ least from their left
    neighbour (flat fills, not eyes or edges), so pixel art keeps its details. Cached by key.
    Images sharing a group (the frames of one animated character) drop the same columns, so
    a face doesn't change from frame to frame. key=False: drawn fresh each frame, not cached.
    drop: the columns to take out, chosen by hand (e.g. the middle of a face, to keep it
    symmetric). Each dropped column is merged into the one on its left, keeping whichever
    pixel stands out more, so 1-LED details survive."""
    if not NARROW:
        return img
    k = key if key is not None else id(img)
    if k is not False and k in _narrowed:
        return _narrowed[k]
    w, h = img.get_size()
    if drop is not None:
        drop = set(drop)
    elif group is not None:
        drop = _drop_sets.get((group, w))
    if drop is None:
        n = round(w * (1 - GW_REAL / GW))
        cols = [[tuple(img.get_at((x, y))) for y in range(h)] for x in range(w)]
        cost = [sum(abs(a - b) for p, q in zip(cols[x], cols[x - 1]) for a, b in zip(p, q))
                if x else 10 ** 9 for x in range(w)]
        drop = set()
        for x in sorted(range(w), key=lambda x: (cost[x], abs(x - w / 2))):
            if len(drop) >= n:
                break
            if x - 1 not in drop and x + 1 not in drop:
                drop.add(x)
        if group is not None:
            _drop_sets[(group, w)] = drop
    src = img.copy()
    for d in sorted(drop):                         # merge d into d - 1
        if d < 1:
            continue
        for y in range(h):
            pk, pd = src.get_at((d - 1, y)), src.get_at((d, y))
            l, r = src.get_at((max(d - 2, 0), y)), src.get_at((min(d + 1, w - 1), y))
            ref = [(a + b) / 2 for a, b in zip(l, r)]
            if sum(abs(a - b) for a, b in zip(pd, ref)) > sum(abs(a - b) for a, b in zip(pk, ref)):
                src.set_at((d - 1, y), pd)
    keep = [x for x in range(w) if x not in drop]
    out = pygame.Surface((len(keep), h), pygame.SRCALPHA)
    for nx, x in enumerate(keep):
        out.blit(src, (nx, 0), (x, 0, 1, h))
    if k is not False:
        _narrowed[k] = out
    return out


def fx(x):
    """An x position from the original 160x106 layout, on this grid (same on 160x106)."""
    return round(x * GW / 160)


def fy(y):
    """A y position from the original 160x106 layout, on this grid (same on 160x106)."""
    return round(y * GH / 106)


if LOGO_BOX == (40, 25):          # the default grows with the screen (54x28 on the 7")
    LOGO_BOX = (fx(40), fy(25))

# LED colours
OFF = (16, 18, 26)           # unlit LED glow
WHITE = (235, 235, 240)
GREY = (140, 146, 165)
DIM = (70, 76, 95)
RULE = (34, 38, 52)
AMBER = (255, 170, 0)
GREEN = (70, 255, 120)
CYAN = (0, 215, 255)
PINK = (255, 90, 200)

# Callsign prefix -> airline colour (brand-ish, brightened for LEDs)
AIRLINE_COLORS = {
    "UAL": (60, 130, 255), "DAL": (240, 50, 70), "AAL": (150, 190, 240), "ENY": (150, 190, 240),
    "SWA": (255, 190, 0), "ASA": (0, 200, 190), "QXE": (0, 200, 190), "JBU": (70, 120, 255),
    "SKW": (90, 150, 255), "FFT": (60, 210, 90), "NKS": (255, 230, 0), "HAL": (190, 90, 255),
    "ACA": (240, 40, 50), "WJA": (0, 170, 200), "BAW": (220, 60, 80), "VIR": (240, 30, 60),
    "EZY": (255, 120, 0), "RYR": (240, 200, 0), "DLH": (255, 190, 0), "AFR": (60, 110, 255),
    "KLM": (0, 170, 240), "UAE": (240, 40, 40), "QTR": (200, 40, 120), "ETD": (220, 180, 110),
    "SIA": (255, 180, 40), "CPA": (0, 190, 150), "ANA": (40, 120, 255), "JAL": (240, 40, 40),
    "QFA": (240, 40, 40), "FDX": (150, 80, 255), "UPS": (220, 160, 50), "AAY": (90, 140, 255),
}

session = requests.Session()
session.headers["User-Agent"] = "FlightBox/2.0 (personal flight display)"


# ---------------------------- data ----------------------------
def haversine_mi(lat1, lon1, lat2, lon2):
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


route_cache = {}
ROUTE_HOOKS = []    # add-on functions (flight, route) -> route, run in the Feed thread


def lookup_route(callsign):
    """Return route dict or None. Cached per callsign."""
    if not callsign:
        return None
    if callsign in route_cache:
        return route_cache[callsign]
    try:
        resp = session.get(ROUTE_URL.format(cs=callsign), timeout=8)
    except requests.RequestException:
        return None  # network hiccup: don't cache, try again next poll
    route = None
    if resp.status_code == 200:
        body = resp.json().get("response")
        fr = body.get("flightroute") if isinstance(body, dict) else None
        if fr:
            o = fr.get("origin") or {}
            d = fr.get("destination") or {}
            route = {
                "airline": (fr.get("airline") or {}).get("name", ""),
                "from_code": o.get("iata_code") or o.get("icao_code") or "???",
                "from_city": o.get("municipality") or o.get("name") or "",
                "to_code": d.get("iata_code") or d.get("icao_code") or "???",
                "to_city": d.get("municipality") or d.get("name") or "",
                "from_pos": (o.get("latitude"), o.get("longitude")),
                "to_pos": (d.get("latitude"), d.get("longitude")),
            }
    route_cache[callsign] = route
    return route


def route_plausible(route, lat, lon):
    """False if flying origin -> plane -> destination is a big detour from the direct
    route. adsbdb often has a stale route for a reused flight number (e.g. RDU->LGA
    for a plane over San Francisco); this catches most of those."""
    try:
        (olat, olon), (dlat, dlon) = route["from_pos"], route["to_pos"]
        direct = haversine_mi(olat, olon, dlat, dlon)
        via = haversine_mi(olat, olon, lat, lon) + haversine_mi(lat, lon, dlat, dlon)
    except (KeyError, TypeError, ValueError):
        return True   # no airport positions: can't judge, keep it
    return via - direct <= max(ROUTE_MIN_DETOUR_MI, ROUTE_MAX_DETOUR * direct)


AIRPORTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "airports.txt")
_airport_cities = None


def airport_city(code):
    """City for an IATA code, from airports.txt (tools/make_airports.py, OurAirports)."""
    global _airport_cities
    if _airport_cities is None:
        _airport_cities = {}
        try:
            for line in open(AIRPORTS_FILE, encoding="utf-8"):
                if "\t" in line and not line.startswith("#"):
                    k, v = line.rstrip("\n").split("\t", 1)
                    _airport_cities[k] = v
        except OSError as e:
            print(f"airports: {e}")
    return _airport_cities.get(code, "")


# Regional airlines fly under a big airline's brand, but broadcast their own callsign
# (SkyWest is "SKW" whether it flies as United Express, Delta Connection, American Eagle
# or Alaska). The FR24 cross-check reads the brand from its feed; cards then show the
# brand's logo, colour and name (BRAND_NAMES, else adsbdb's name for the brand's code).
REGIONAL_AIRLINES = ("SKW", "RPA", "ENY", "QXE", "ASH", "JIA", "PDT", "EDV", "GJS",
                     "AWI", "CPZ", "JZA", "ASQ", "UCA", "SCX")
BRAND_NAMES = {"UAL": "United Express", "DAL": "Delta Connection",
               "AAL": "American Eagle", "ASA": "Alaska Airlines", "ACA": "Air Canada Express",
               "AMX": "Aeromexico Connect"}


def airline_code(f):
    """ICAO code of the airline whose logo and colour a card shows: the brand a regional
    airline flies for (flight_brand), else the callsign's prefix."""
    brand, op = flight_brand(f)
    return (brand or op).upper()


class FR24Routes:
    """Cross-checks routes with Flightradar24's live-map feed. adsbdb keeps stale routes
    for reused flight numbers, and route_plausible() drops the impossible ones. For those
    (and flights adsbdb doesn't know) this asks FR24, and its answer then also replaces
    adsbdb's for every other plane it covered. It also tells which brand a regional
    airline (REGIONAL_AIRLINES) is flying for. One request covers the whole area, made
    only when a route or a regional's brand is missing, at most once per
    FR24_MIN_SECONDS; any failure keeps adsbdb's result and backs off. Runs in the Feed
    thread only, so no lock is needed."""

    def __init__(self):
        self.known = {}      # (hex, callsign) -> ((from, to, brand) or None, time)
        self.next_fetch = 0

    def _fetch(self, now):
        self.next_fetch = now + FR24_MIN_SECONDS
        dlat = RADIUS_NM / 60
        dlon = dlat / max(0.2, math.cos(math.radians(HOME_LAT)))
        url = FR24_FEED_URL.format(n=HOME_LAT + dlat, s=HOME_LAT - dlat,
                                   w=HOME_LON - dlon, e=HOME_LON + dlon)
        try:
            resp = session.get(url, timeout=8)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as e:
            print(f"fr24: {e!r}, backing off")
            self.next_fetch = now + FR24_BACKOFF_SECONDS
            return False
        for v in data.values():
            # [hex, lat, lon, track, alt, gs, squawk, radar, type, reg, time,
            #  from, to, flight, ground, vrate, callsign, glider, airline]
            # "airline" is the brand: e.g. UAL for a SkyWest flight sold as United.
            if not (isinstance(v, list) and len(v) > 18):
                continue
            cs = str(v[16]).strip().upper()
            o, d = str(v[11] or "").upper(), str(v[12] or "").upper()
            brand = str(v[18] or "").upper()
            brand = brand if len(brand) == 3 and brand.isalpha() and brand != cs[:3] else ""
            if (o and d) or brand:
                self.known[(str(v[0]).lower(), cs)] = ((o, d, brand), now)
        self.known = {k: x for k, x in self.known.items() if now - x[1] < FR24_KEEP_SECONDS}
        return True

    def __call__(self, f, route):
        """FR24's route wins whenever we already have it (adsbdb can be wrong even when
        plausible), but FR24 is only asked when the route (or a regional's brand) is missing."""
        if not FR24_ROUTES:
            return route
        cs = (f.get("raw_callsign") or "").upper()
        key = ((f.get("hex") or "").lstrip("~").lower(), cs)
        now = time.time()
        hit = self.known.get(key)
        if hit and hit[0] is None and now - hit[1] > FR24_MISS_SECONDS:
            hit = None                                  # ask again
        missing = not (route and route.get("from_code")) or cs[:3] in REGIONAL_AIRLINES
        if hit is None and missing and now >= self.next_fetch and self._fetch(now):
            hit = self.known.setdefault(key, (None, now))   # not in FR24: a miss
        if not hit or hit[0] is None:
            return route
        o, d, brand = hit[0]
        out = dict(route or {})
        if o and d:
            out.update(from_code=o, from_city=airport_city(o), to_code=d, to_city=airport_city(d))
            out.pop("from_pos", None)
            out.pop("to_pos", None)
        if brand:
            out["brand"] = brand
            out.setdefault("operator", out.get("airline", ""))     # e.g. SkyWest, shown beneath
            out["airline"] = BRAND_NAMES.get(brand) or out.get("airline", "")
        out.setdefault("airline", "")
        return out


fr24_routes = FR24Routes()


def fetch_flights():
    url = API_URL.format(lat=HOME_LAT, lon=HOME_LON, r=RADIUS_NM)
    resp = session.get(url, timeout=10)
    resp.raise_for_status()
    data = resp.json()
    planes = data.get("ac") or data.get("aircraft") or []
    out = []
    for p in planes:
        lat, lon, alt = p.get("lat"), p.get("lon"), p.get("alt_baro")
        if lat is None or lon is None or not isinstance(alt, (int, float)):
            continue  # no position, or alt_baro == "ground"
        if not MIN_ALT_FT <= alt <= MAX_ALT_FT:
            continue
        dist = haversine_mi(HOME_LAT, HOME_LON, lat, lon)
        if dist > RADIUS_NM * 1.15078:
            continue  # local receivers return everything they hear
        cs = (p.get("flight") or "").strip()
        out.append({
            "callsign": cs or p.get("r") or p.get("hex", "").upper(),
            "raw_callsign": cs,
            "reg": p.get("r") or "",
            "type": p.get("desc") or p.get("t") or "",
            "type_code": (p.get("t") or "").upper(),
            "category": (p.get("category") or "").upper(),
            "alt": alt,
            "gs": p.get("gs") or 0,
            "dist": dist,
            "hex": p.get("hex", ""),
            "lat": lat,
            "lon": lon,
            "track": p.get("track"),
            "fix_time": time.time() - float(p.get("seen_pos") or 0),
        })
    out.sort(key=lambda f: f["dist"])
    out = out[:MAX_FLIGHTS]
    for f in out:
        route = lookup_route(f["raw_callsign"])
        if route and ROUTE_CHECK and not route_plausible(route, f["lat"], f["lon"]):
            route = {"airline": route["airline"]}   # airline (from the callsign) is still right
        route = fr24_routes(f, route)
        for hook in ROUTE_HOOKS:
            try:
                route = hook(f, route)
            except Exception as e:   # an add-on bug must not stop the flight feed
                print(f"route hook {getattr(hook, '__name__', hook)}: {e!r}")
        f["route"] = route
    return out


class Feed:
    def __init__(self):
        self.lock = threading.Lock()
        self.flights = []
        self.trails = {}   # hex -> recent (lat, lon) positions, for the map
        self.status = "Loading flights..."

    def run(self):
        while True:
            try:
                flights = fetch_flights()
                with self.lock:
                    seen = set()
                    for f in flights:
                        tr = self.trails.setdefault(f["hex"], collections.deque(maxlen=TRAIL_POINTS))
                        if not tr or tr[-1] != (f["lat"], f["lon"]):
                            tr.append((f["lat"], f["lon"]))
                        f["trail"] = list(tr)
                        seen.add(f["hex"])
                    for h in list(self.trails):
                        if h not in seen:
                            del self.trails[h]
                    self.flights = flights
                    self.status = "ok"
            except Exception as e:  # keep running whatever happens
                with self.lock:
                    self.status = f"Network error ({type(e).__name__})"
            else:
                try:
                    missing_logos.note(flights)
                except Exception as e:   # a full disk etc. must not stop the feed
                    print(f"missing logos: {e!r}")
            time.sleep(POLL_SECONDS)


class MissingLogos:
    """Counts the flights of airlines that have no logo file, in MISSING_LOGO_LOG, so the
    gaps that show up most can be filled first (tools/missing_logos.py ranks them). Called
    from the Feed thread, so the file I/O never touches the render loop."""

    def __init__(self):
        self.data, self.seen, self.has = None, set(), {}
        self.next_save, self.dirty = 0, False

    def note(self, flights):
        if not MISSING_LOGO_LOG:
            return
        if self.data is None:
            try:
                self.data = json.load(open(MISSING_LOGO_LOG))
            except (OSError, ValueError):
                self.data = {}
        today = datetime.date.today().isoformat()
        for f in flights:
            cs = f.get("raw_callsign", "")
            brand, op = flight_brand(f)
            code = brand or op
            if not (_is_airline_code(code) and cs[3:4].isdigit()):
                continue                     # private flights (N-numbers) have no airline
            if code not in self.has:
                self.has[code] = os.path.isfile(os.path.join(LOGO_DIR, f"{code}.png"))
            key = (code, cs, f.get("hex"), today)   # count each flight once a day
            if self.has[code] or key in self.seen:
                continue
            self.seen.add(key)
            e = self.data.setdefault(code, {"flights": 0, "first_seen": today})
            e.update(flights=e["flights"] + 1, last_seen=today, example=cs, type=f.get("type_code", ""))
            e["name"] = (f.get("route") or {}).get("airline") or e.get("name", "")
            self.dirty = True
        if self.dirty and time.time() >= self.next_save:
            tmp = MISSING_LOGO_LOG + ".tmp"
            with open(tmp, "w") as fh:
                json.dump(self.data, fh, indent=1, sort_keys=True)
            os.replace(tmp, MISSING_LOGO_LOG)
            self.next_save, self.dirty = time.time() + MISSING_LOGO_SAVE_SECONDS, False
            self.seen = {k for k in self.seen if k[3] == today}


missing_logos = MissingLogos()



# ---------------------- aircraft classes ----------------------
HELI_TYPES = {
    "R22", "R44", "R66", "B06", "B407", "B412", "B429", "B505", "EC20", "EC30", "EC35",
    "EC45", "EC55", "EC75", "AS50", "AS55", "AS65", "AS32", "A109", "A119", "A139",
    "A169", "H160", "S76", "S92", "H60", "UH60", "MD52", "MD60", "BK17", "EH10",
    "B47G", "EN28", "EN48",
}
# ICAO type code (or its start) -> sprite. The longest matching entry wins, so a
# whole code can override its family (e.g. "A310" is a widebody, "A31" isn't).
KIND_PREFIXES = {
    "heavy": "A30 A310 A33 A34 A35 B76 B77 B78 MD11 DC10 IL96 C17 C5M KC10 KC46",
    "jumbo": "B74",
    "superjumbo": "A38",
    "jet": "A31 A32 A19N A20N A21N B72 B73 B37M B38M B39M B3XM B75 C135 K35R E3TF P8",
    "regional": "E17 E19 E29 E75 J328 BCS1 BCS3 B461 B462 B463 RJ70 RJ85 RJ1H",
    "rearjet": "CRJ MD8 MD9 B712 DC9 E135 E145 F70 F100",
    "bizjet": ("E35L C25 C50 C51 C52 C55 C56 C65 C68 C70 C75 GLF GLEX GL5T GL7T GA5C GA6C GA7C "
               "GA8C CL30 CL35 CL60 LJ E50P E55P E545 E550 FA F2TH F900 H25 HDJT PC24 SF50 "
               "PRM1 BE40 G150 G280 ASTR GALX EA50 C680 C700"),
    "turboprop": ("AT4 AT7 DH8 DHC6 DHC7 SF34 JS31 JS32 JS41 E120 B190 SW4 D328 F50 C130 "
                  "C30J AN26 L410 CN35 C295 A400 C27J SB20"),
    "twin": ("B350 BE20 BE30 BE9L BE9T BE10 BE55 BE58 BE60 BE76 BE95 PA23 PA27 PA30 PA31 PA34 "
             "PA44 PA60 C310 C320 C335 C340 C402 C404 C414 C421 C425 C441 DA42 DA62 P68 P180 "
             "AC50 AC90 AC95 MU2 AEST"),
    "small": ("C150 C152 C162 C170 C172 C175 C177 C180 C182 C185 C188 C195 C205 C206 C207 "
              "C210 T206 T210 P210 C72R C82R C82S C82T C77R C337 C208 HUSK CH7 BL8 J3 PA12 PA18 "
              "PA20 PA22 S108 M7 KODI GA8 DHC2 DHC3 BE17 SAVG AR11 CC11 GLST TAYD TAIL S1 GLID"),
    "lowwing": ("SR2 S22T PA2 PA32 PA38 PA46 P28 P32 P46 BE23 BE24 BE33 BE35 BE36 BT36 M20 DA40 "
                "DV20 DA20 RV TBM PC12 M600 COL3 COL4 LANC EVOT AA1 AA5 AC11 TB2 TAMP TOBA G115 "
                "PA24 PA25 TRIN EPIC SLG4 CRUZ BL17 SONX PTS EAGL E300 EDGE ERCO"),
    "blimp": "SHIP",                              # airships: LTA's Pathfinder at Moffett, Goodyear
    "heli": "GYRO",                               # autogyros
}
KIND_BY_PREFIX = {p: k for k, ps in KIND_PREFIXES.items() for p in ps.split()}
CATEGORY_KIND = {"A1": "small", "A2": "bizjet", "A5": "heavy", "B1": "small", "B4": "small", "B6": "small"}


def aircraft_kind(f):
    t, cat = f.get("type_code", ""), f.get("category", "")
    desc = (f.get("type") or "").upper()
    if cat == "A7" or t in HELI_TYPES or "HELICOPTER" in desc or "COPTER" in desc:
        return "heli"
    for n in range(len(t), 0, -1):
        if t[:n] in KIND_BY_PREFIX:
            return KIND_BY_PREFIX[t[:n]]
    return CATEGORY_KIND.get(cat, "jet")


# ---------------- pixel-art sprites (20 x 12 LEDs) ----------------
# A = airline colour, W = white body, Y = windows, G = grey, R = red light
SPRITES = {
    "jet": [[
        "A",
        "AA",
        "AAA",
        "AAWWWWWWWWWWWWWW",
        "AWWYWYWYWYWYWYWWYYW",
        "WWWWWWWWWWWWWWWWWWWW",
        ".AAAAAAAAAAAAAAAAAA",
        "......GGGGG",
        ".......GGG",
    ]],
    "heavy": [[                                   # twin widebodies: one engine shows in side view
        "AA",
        "AAA",
        "AAAA",
        "AAAAWWWWWWWWWWWWWW",
        "WWWWWWWWWWWWWWWWWWW",
        "WWWYWYWYWYWYWYWYWYYW",
        "WWWWWWWWWWWWWWWWWWWW",
        ".AAAAAAAAAAAAAAAAAA",
        ".....GGGGGGGGGGG",
        ".........WWWWWG",
        ".........WWWWWG",
    ]],
    "jumbo": [[                                   # 747: the hump
        "AA",
        "AAA..........WWWW",
        "AAAA......WWWYWYYW",
        "AAAAWWWWWWWWWWWWWWW",
        "WWWYWYWYWYWYWYWYWWYW",
        "WWWWWWWWWWWWWWWWWWWW",
        ".AAAAAAAAAAAAAAAAAAA",
        "....GGGGGGGGGGGGG",
        "....WWWG...WWWWWG",
        "....WWWG...WWWWWG",
    ]],
    "superjumbo": [[                              # A380: two full decks
        "AA",
        "AAA..WWWWWWWWWWWW",
        "AAAAWWYWYWYWYWYWYWW",
        "AAAAWWWWWWWWWWWWWWWW",
        "WWWYWYWYWYWYWYWYWYYW",
        "WWWWWWWWWWWWWWWWWWWW",
        ".AAAAAAAAAAAAAAAAAAA",
        "....GGGGGGGGGGGGG",
        "....WWWG...WWWWWG",
        "....WWWG...WWWWWG",
    ]],
    "regional": [[                                # E-jets, A220: short, engines under the wing
        "..A",
        "..AA",
        "..AAWWWWWWWWWWW",
        "..AWWYWYWYWYWYWWYW",
        "..WWWWWWWWWWWWWWWWW",
        "...AAAAAAAAAAAAAAA",
        "........GGGG",
        ".........GG",
    ]],
    "rearjet": [[                                 # CRJ, MD-80, 717: T-tail, engines at the back
        "AAAA",
        ".AA",
        ".AGGGG",
        ".GGGGWWWWWWWWWWW",
        ".AWWYWYWYWYWYWYWWYW",
        ".WWWWWWWWWWWWWWWWWWW",
        "..AAAAAAAAAAAAAAAAA",
        "..........GG",
    ]],
    "bizjet": [[                                  # Citation, Gulfstream, Challenger
        "",
        "..AAAA",
        "...AA",
        "...AGGGWWWWWWW",
        "....GGGWYWYWYWWWYW",
        "....WWWWWWWWWWWWWWW",
        "......AAAAAAAAAAAA",
        "...........GG",
    ]],
    "turboprop": [                                # Q400, ATR: high wing, T-tail, prop on the wing
        [
            "AAAAA",
            "..AA..............G",
            "..AA....GGGGGGGGG.G",
            "..AWWWWWWWWWWGGGGRG",
            ".WWYWYWYWYWYWYWWWYYW",
            ".WWWWWWWWWWWWWWWWWWW",
            "..AAAAAAAAAAAAAAAAA",
            "...........G....G",
        ],
        [
            "AAAAA",
            "..AA",
            "..AA....GGGGGGGGG.G",
            "..AWWWWWWWWWWGGGGRG",
            ".WWYWYWYWYWYWYWWWYGW",
            ".WWWWWWWWWWWWWWWWWWW",
            "..AAAAAAAAAAAAAAAAA",
            "...........G....G",
        ],
    ],
    "small": [                                    # Cessna: wing on top of the cabin, with a strut
        [
            "",
            "....GGGGGGGGGGGG",
            "A.......G.WYYYW",
            "AA.......GWYYYWW...G",
            "AWWWWWWWWWWWWWWWWWRG",
            ".WWAAAAAAAAAAAAAAWWG",
            "........G.....G....G",
            ".......GGG...GGG",
        ],
        [
            "",
            "....GGGGGGGGGGGG",
            "A.......G.WYYYW....G",
            "AA.......GWYYYWW...G",
            "AWWWWWWWWWWWWWWWWWRG",
            ".WWAAAAAAAAAAAAAAWW",
            "........G.....G",
            ".......GGG...GGG",
        ],
    ],
    "lowwing": [                                  # Cirrus, Piper, Bonanza, PC-12
        [
            "",
            "",
            "A.........WYYW",
            "AA.......WWYYYW....G",
            "AWWWWWWWWWWWWWWWWW.G",
            ".WWAAAAAAAAAAAAAWWWG",
            "......GGGGGGGGGGG..G",
            ".........G....G",
            "........GGG..GGG",
        ],
        [
            "",
            "",
            "A.........WYYW.....G",
            "AA.......WWYYYW....G",
            "AWWWWWWWWWWWWWWWWW",
            ".WWAAAAAAAAAAAAAWWW",
            "......GGGGGGGGGGG",
            ".........G....G....G",
            "........GGG..GGG...G",
        ],
    ],
    "twin": [                                     # Baron, Seneca, King Air: an engine on each
        [                                         # wing, the far one peeking out above the body
            "",
            "",
            "A.........GGGGGG.G",
            "AA.......WWYYYWGRG",
            "AWWWWWWWWWWWWWWWWW",
            ".WWAAAAAAAAAAAAAAWW",
            "....GGGGGGWWWWWWWR.G",
            "..........WWWWWWW..G",
            ".............G...G",
        ],
        [
            "",
            "",
            "A.........GGGGGG..G",
            "AA.......WWYYYWGR.G",
            "AWWWWWWWWWWWWWWWWW",
            ".WWAAAAAAAAAAAAAAWW",
            "....GGGGGGWWWWWWWRG",
            "..........WWWWWWW.G",
            ".............G...G",
        ],
    ],
    "blimp": [[
        "....WWWWWWWWWW",
        "..WWWWWWWWWWWWWW",
        ".AWWWWWWWWWWWWWWWW",
        "AAWWWWWWWWWWWWWWWWW",
        "AAWWWWWWWWWWWWWWWWW",
        ".AWWWWWWWWWWWWWWWW",
        "..WWWWWWWWWWWWWW",
        "....WWWWWWWWWW",
        ".......GYYYYG",
    ]],
    "heli": [
        [
            "GGGGGGGGGGGGGGGGGGG",
            ".........G",
            "........WWWWWW",
            "AAAAAAAWWWWWWYYYW",
            "A.....WWWWWWWWYYYW",
            "A......WWWWWWWWWW",
            ".......G.......G",
            "......GGGGGGGGGGGG",
        ],
        [
            "....GGGGGGGGGGG",
            ".........G",
            "........WWWWWW",
            "AAAAAAAWWWWWWYYYW",
            "A.....WWWWWWWWYYYW",
            "A......WWWWWWWWWW",
            ".......G.......G",
            "......GGGGGGGGGGGG",
        ],
    ],
}
SPRITE_W = 20

# ------------------------ 5x7 LED font ------------------------
FONT = {
    "A": ".###.#...##...#######...##...##...#", "B": "####.#...##...#####.#...##...#####.",
    "C": ".###.#...##....#....#....#...#.###.", "D": "####.#...##...##...##...##...#####.",
    "E": "######....#....####.#....#....#####", "F": "######....#....####.#....#....#....",
    "G": ".###.#...##....#.####...##...#.####", "H": "#...##...##...#######...##...##...#",
    "I": ".###...#....#....#....#....#...###.", "J": "..###...#....#....#....#.#..#..##..",
    "K": "#...##..#.#.#..##...#.#..#..#.#...#", "L": "#....#....#....#....#....#....#####",
    "M": "#...###.###.#.##.#.##...##...##...#", "N": "#...##...###..##.#.##..###...##...#",
    "O": ".###.#...##...##...##...##...#.###.", "P": "####.#...##...#####.#....#....#....",
    "Q": ".###.#...##...##...##.#.##..#..##.#", "R": "####.#...##...#####.#.#..#..#.#...#",
    "S": ".#####....#.....###.....#....#####.", "T": "#####..#....#....#....#....#....#..",
    "U": "#...##...##...##...##...##...#.###.", "V": "#...##...##...##...##...#.#.#...#..",
    "W": "#...##...##...##.#.##.#.##.#.#.#.#.", "X": "#...##...#.#.#...#...#.#.#...##...#",
    "Y": "#...##...#.#.#...#....#....#....#..", "Z": "#####....#...#...#...#...#....#####",
    "0": ".###.#...##..###.#.###..##...#.###.", "1": "..#...##....#....#....#....#...###.",
    "2": ".###.#...#....#...#...#...#...#####", "3": "#####...#...#.....#.....##...#.###.",
    "4": "...#...##..#.#.#..#.#####...#....#.", "5": "######....####.....#....##...#.###.",
    "6": "..##..#...#....####.#...##...#.###.", "7": "#####....#...#...#...#....#....#...",
    "8": ".###.#...##...#.###.#...##...#.###.", "9": ".###.#...##...#.####....#...#..##..",
    " ": "." * 35, "-": "...............#####...............",
    ".": "." * 25 + ".##...##..", ",": "." * 20 + ".##....#...#...",
    ":": "......##...##........##...##.......", "/": ".....#...#...#...#...#....#........",
    "'": "..#....#...#.......................", "&": ".##..#..#.#.#...#...#.#.##..#..##.#",
    "(": "...#...#...#....#....#.....#.....#.", ")": ".#.....#.....#....#....#...#...#...",
    "?": ".###.#...#....#...#...#.........#..", ">": ".#.....#.....#.....#...#...#...#...",
    "+": ".......#....#..#####..#....#.......", "!": "..#....#....#....#....#.........#..",
    "%": "##...##..#...#...#...#...#..##...##",
}


HEART = "\x01"   # font slot for a little heart
FONT.update({k: "".join(rows) for k, rows in {   # extra glyphs, 7 rows of 5
    HEART: (".....", ".#.#.", "#####", "#####", ".###.", "..#..", "....."),
    "<": ("...#.", "..#..", ".#...", "#....", ".#...", "..#..", "...#."),
    ";": (".....", "..#..", ".....", ".....", "..#..", "..#..", ".#..."),
    '"': (".#.#.", ".#.#.", ".....", ".....", ".....", ".....", "....."),
    "=": (".....", ".....", "#####", ".....", "#####", ".....", "....."),
    "*": (".....", "#.#.#", ".###.", "#####", ".###.", "#.#.#", "....."),
    "#": (".#.#.", ".#.#.", "#####", ".#.#.", "#####", ".#.#.", ".#.#."),
    "@": (".###.", "#...#", "#.###", "#.#.#", "#.###", "#....", ".###."),
    "_": (".....", ".....", ".....", ".....", ".....", ".....", "#####"),
}.items()})
_HEART_MARKS = ("<3", "❤️", "❤", "♥", "\U0001F495", "\U0001F496",
                "\U0001F497", "\U0001F493", "\U0001F49E", "\U0001F498", "\U0001F49D",
                "\U0001F60D", "\U0001F970", "\U0001F618", "\U0001F9E1", "\U0001F49C",
                "\U0001F499", "\U0001F49A", "\U0001F49B", "\U0001F90D", "\U0001F5A4")


# Colour glyphs: add-ons can register characters (e.g. emoji mapped to private-use
# code points) that are drawn as small colour images instead of 5x7 font glyphs.
# Each takes two text cells (11x7 px at scale 1): clean() puts WIDE after it.
COLOR_GLYPHS = {}   # char -> {scale: Surface 7*scale px tall}; missing scales are scaled up
TEXT_HOOKS = []     # functions str -> str that clean() runs first (e.g. emoji -> glyph chars)
WIDE = "\x02"       # blank second cell of a colour glyph
FONT[WIDE] = "." * 35


def clean(text):
    """Upper-case, strip accents, replace anything the font can't draw."""
    text = str(text)
    for hook in TEXT_HOOKS:
        text = hook(text)
    for mark in _HEART_MARKS:            # emoji / <3 hearts -> LED heart
        text = text.replace(mark, HEART)
    if text.isascii():                   # fast path: plain text, no colour glyphs
        return "".join(c if c in FONT else "?" for c in text.upper())
    out = []
    for c in text:
        if c in COLOR_GLYPHS:
            out += (c, WIDE)
        elif c != WIDE:                  # WIDE is re-added above, so clean() is idempotent
            for d in unicodedata.normalize("NFKD", c).encode("ascii", "ignore").decode().upper():
                out.append(d if d in FONT else "?")
    return "".join(out)


# ------------------------ LED renderer ------------------------
class LED:
    def __init__(self):
        self.surf = pygame.Surface((GW, GH))
        # full-size layer for text and sprites when the canvas is squeezed (see GW_REAL)
        self.top = pygame.Surface((GW_REAL, GH), pygame.SRCALPHA) if NARROW else None
        self.protected = []             # canvas spans to keep unsqueezed this frame
        self.hires = []                 # full-resolution pictures over the LEDs (add_hires)
        self._glyphs, self._texts, self._sprites = {}, {}, {}

    def clear(self):
        self.surf.fill(OFF)
        self.hires = []

    def add_hires(self, fn):
        """fn(screen, rect) draws a smooth, full-resolution picture over the LED grid this
        frame (rect = where the LEDs are on the screen). Cleared by clear()."""
        self.hires.append(fn)

    def frame(self):
        """The finished picture, GW_REAL x GH: the canvas squeezed onto the real columns with
        the top layer on it. Starts the next frame's top layer fresh."""
        if not NARROW:
            return self.surf
        out = squeeze(self.surf, self.protected)
        out.blit(self.top, (0, 0))
        self.top.fill((0, 0, 0, 0))
        self.protected = []
        return out

    def dim(self, k):
        """Darken everything drawn so far by k (0 = unchanged, 1 = black): the canvas and,
        when squeezed, the top layer too (text, sprites), for fades."""
        if k <= 0:
            return
        black = pygame.Surface((GW, GH))
        black.set_alpha(int(255 * min(1.0, k)))
        self.surf.blit(black, (0, 0))
        if NARROW:
            m = int(255 * (1 - min(1.0, k)))
            self.top.fill((m, m, m, 255), special_flags=pygame.BLEND_RGBA_MULT)

    def protect(self, x0, x1):
        """Keep canvas columns x0..x1 unsqueezed this frame (a character's face), when
        squeezed: the dropped columns move just outside."""
        if NARROW:
            self.protected.append((int(x0), int(x1)))

    def blit_top(self, img, x, y, key=None, group=None, narrow=True, drop=None):
        """Blit a picture (logo, sprite, moving character) at canvas (x, y), narrowed once
        instead of squeezed with the page, so it keeps its details and doesn't change as it
        moves. Pass the same group for all frames of one character. narrow=False keeps its
        full width (for art that looks better unsqueezed)."""
        if not NARROW:
            self.surf.blit(img, (x, y))
            return img.get_width()
        n = narrow_img(img, key, group, drop) if narrow else img
        self.top.blit(n, (real_x(x + img.get_width() / 2) - n.get_width() // 2, y))
        return img.get_width()

    def text_box(self, text, x, y, color, bg, pad=3, h=9, border=None):
        """Text on a filled box (a sign) whose left edge is at canvas x, padded pad LEDs on
        each side on the glass. Box and letters go on the same layer, so they always line up.
        Returns the box width in canvas columns."""
        dest, rx = (self.top, real_x(x)) if NARROW else (self.surf, x)
        w = self.text_surf(clean(text), color).get_width() + 2 * pad
        if bg is not None:
            pygame.draw.rect(dest, bg, (rx, y, w, h))
        if border:
            pygame.draw.rect(dest, border, (rx, y, w, h), 1)
        self._text(dest, text, rx + pad, y + (h - 7) // 2, color, 1, "left", None, None)
        return cols(w) if NARROW else w

    def span(self, x1, x2):
        """(surface, x1, x2) to draw a regular pattern (dots, dashes) from canvas x1 to x2:
        the real columns on the top layer when squeezed, so its rhythm stays even."""
        if NARROW:
            return self.top, real_x(x1), real_x(x2)
        return self.surf, int(x1), int(x2)

    def circle(self, color, cx, cy, r, clip=None):
        """A filled circle of radius r centred on canvas (cx, cy). When squeezed it goes on the
        top layer as an evenly narrowed oval, so it looks round on the glass instead of
        losing one column on one side. clip: canvas rect (x, y, w, h) to keep it inside."""
        if not NARROW:
            if clip:
                self.surf.set_clip(pygame.Rect(clip))
            pygame.draw.circle(self.surf, color, (round(cx), round(cy)), r)
            self.surf.set_clip(None)
            return
        h = 2 * r + 1
        w = max(1, round(h * GW_REAL / GW))
        if clip:
            x0, x1 = real_x(clip[0]), real_x(clip[0] + clip[2])
            self.top.set_clip(pygame.Rect(x0, clip[1], x1 - x0, clip[3]))
        pygame.draw.ellipse(self.top, color, (real_x(cx) - w // 2, round(cy) - r, w, h))
        self.top.set_clip(None)

    def page_dots(self, n, i, cx, y):
        """n page dots (2x2, 4 apart) centred on canvas x cx, dot i lit. On the top layer
        when squeezed, so every dot and gap stays the same size."""
        dest, cx = (self.top, real_x(cx)) if NARROW else (self.surf, cx)
        x0 = cx - (n * 4 - 2) // 2
        for k in range(n):
            pygame.draw.rect(dest, WHITE if k == i else DIM, (x0 + k * 4, y, 2, 2))

    def text_width(self, text, scale=1):
        """Width of text in canvas columns."""
        w = self.text_surf(clean(text), WHITE, scale).get_width()
        return round(w * GW / GW_REAL) if NARROW else w

    def glyph(self, ch, color):
        key = (ch, color)
        if key not in self._glyphs:
            g = pygame.Surface((5, 7), pygame.SRCALPHA)
            for i, bit in enumerate(FONT[ch]):
                if bit == "#":
                    g.set_at((i % 5, i // 5), color)
            self._glyphs[key] = g
        return self._glyphs[key]

    def text_surf(self, text, color, scale=1):
        key = (text, color, scale)
        if key not in self._texts:
            if len(self._texts) > 400:
                self._texts.clear()
            w = max(1, len(text) * 6 - 1)
            s = pygame.Surface((w, 7), pygame.SRCALPHA)
            for i, ch in enumerate(text):
                if ch not in COLOR_GLYPHS:
                    s.blit(self.glyph(ch, color), (i * 6, 0))
            if scale > 1:
                s = pygame.transform.scale(s, (w * scale, 7 * scale))
            for i, ch in enumerate(text):        # colour glyphs, centred in their 2 cells
                if ch in COLOR_GLYPHS:
                    imgs = COLOR_GLYPHS[ch]
                    img = imgs.get(scale)
                    if img is None:
                        base = imgs[min(imgs)]
                        f = 7 * scale / base.get_height()
                        img = pygame.transform.scale(base, (round(base.get_width() * f), 7 * scale))
                    s.blit(img, (i * 6 * scale + (11 * scale - img.get_width()) // 2, 0))
            self._texts[key] = s
        return self._texts[key]

    def text(self, text, x, y, color, scale=1, align="left", max_w=None, scroll_t=None):
        """Draw text. If it is wider than max_w it scrolls (marquee) or is cut.
        Returns its width in canvas columns."""
        if NARROW:        # normal-width letters on the top layer, at the squeezed position
            k = GW_REAL / GW
            w = self._text(self.top, text, real_x(x), y, color, scale, align,
                           None if max_w is None else max(1, int(max_w * k)), scroll_t)
            return round(w / k)
        return self._text(self.surf, text, x, y, color, scale, align, max_w, scroll_t)

    def _text(self, dest, text, x, y, color, scale, align, max_w, scroll_t):
        text = clean(text)
        s = self.text_surf(text, color, scale)
        w = s.get_width()
        if max_w is not None and w > max_w:
            if scroll_t is not None:  # marquee
                if align == "right":
                    x -= max_w
                gap = 18 * scale
                off = int(scroll_t * 14) % (w + gap)
                dest.set_clip(pygame.Rect(x, y, max_w, s.get_height()))
                dest.blit(s, (x - off, y))
                dest.blit(s, (x - off + w + gap, y))
                dest.set_clip(None)
                return max_w
            n = max(0, (max_w + scale) // (6 * scale))
            s = self.text_surf(text[:n], color, scale)
            w = s.get_width()
        if align == "center":
            x -= w // 2
        elif align == "right":
            x -= w
        dest.blit(s, (x, y))
        return w

    def sprite(self, kind, color, x, y, frame=0, scale=1):
        frames = SPRITES[kind]
        rows = frames[frame % len(frames)]
        key = (kind, color, frame % len(frames), scale)
        if key not in self._sprites:
            pal = {"A": color, "W": WHITE, "Y": (255, 210, 90), "G": GREY, "R": (255, 40, 40)}
            s = pygame.Surface((SPRITE_W, 12), pygame.SRCALPHA)
            for ry, row in enumerate(rows):
                for rx, c in enumerate(row[:SPRITE_W]):
                    if c in pal:
                        s.set_at((rx, ry), pal[c])
            if scale > 1:
                s = pygame.transform.scale(s, (SPRITE_W * scale, 12 * scale))
            self._sprites[key] = s
        self.blit_top(self._sprites[key], x, y, key=("sprite",) + key)

    def hline(self, x1, x2, y, color):
        pygame.draw.line(self.surf, color, (x1, y), (x2, y))


def make_grid_mask():
    """Black mask with a transparent hole for each LED, giving the dot-matrix look."""
    p = LED_PITCH
    mask = pygame.Surface((GW_REAL * p, GH * p), pygame.SRCALPHA)
    mask.fill((0, 0, 0, 255))
    d = max(1, p - 1)
    for gy in range(GH):
        for gx in range(GW_REAL):
            mask.fill((0, 0, 0, 0), (gx * p, gy * p, d, d))
            if d >= 3 and LED_ROUND_DOTS:   # optional rounded corners on bigger LEDs
                for cx, cy in ((0, 0), (d - 1, 0), (0, d - 1), (d - 1, d - 1)):
                    mask.set_at((gx * p + cx, gy * p + cy), (0, 0, 0, 255))
    return mask


# --------------------------- weather ----------------------------
class Weather:
    """Background thread: current temperature + WMO weather code from Open-Meteo
    (free, no key). The location is rounded to 0.1 degree (~10 km) before it's sent."""

    def __init__(self):
        self.lock = threading.Lock()
        self.current = None      # {"temp": float, "code": int, "day": bool, "time": epoch}

    def run(self):
        while True:
            url = WEATHER_URL.format(lat=HOME_LAT, lon=HOME_LON,
                                     unit="celsius" if USE_METRIC else "fahrenheit")
            try:
                resp = session.get(url, timeout=10)
                resp.raise_for_status()
                cur = resp.json()["current"]
                data = {"temp": float(cur["temperature_2m"]), "code": int(cur["weather_code"]),
                        "day": bool(cur.get("is_day", 1)), "time": time.time()}
                with self.lock:
                    self.current = data
            except (requests.RequestException, ValueError, KeyError, TypeError) as e:
                print(f"weather: {e!r}")
            time.sleep(WEATHER_POLL_SECONDS)

    def get(self):
        with self.lock:
            cur = self.current
        if cur and time.time() - cur["time"] < WEATHER_MAX_AGE:
            return cur
        return None


weather = Weather()


def weather_kind(code, day=True):
    """WMO weather code -> icon name."""
    if code == 0:
        return "sun" if day else "moon"
    if code in (1, 2):
        return "partly" if day else "partly_night"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code >= 95:
        return "storm"
    return "rain"            # drizzle 51-57, rain 61-67, showers 80-82


# 9x7 pixel icons, two frames each (a little animation). Letters = WEATHER_PAL colours.
WEATHER_ICONS = {
    "sun": (("....Y....", ".Y.....Y.", "...YYY...", "Y.YYYYY.Y", "...YYY...", ".Y.....Y.", "....Y...."),
            (".........", "....Y....", "..YYYYY..", ".YYYYYYY.", "..YYYYY..", "....Y....", ".........")),
    "moon": (("...MM....", "..MM...S.", ".MM......", ".MM......", ".MM...S..", "..MM.....", "...MM...."),
             ("...MM..S.", "..MM.....", ".MM......", ".MM...S..", ".MM......", "..MM.....", "...MM....")),
    "partly": (("...Y.....", ".Y.YY.Y..", "..YYGG...", "YYYGWWG..", "..GWWWWG.", ".GWWWWWWG", ".GGGGGGG."),
               (".........", "...YY....", ".YYYGG...", "..YGWWG..", "..GWWWWG.", ".GWWWWWWG", ".GGGGGGG.")),
    "partly_night": (("..MM.....", ".MM......", ".M..GG...", ".MMGWWG..", "..GWWWWG.", ".GWWWWWWG", ".GGGGGGG."),
                     ("..MM..S..", ".MM......", ".M..GG...", ".MMGWWG..", "..GWWWWG.", ".GWWWWWWG", ".GGGGGGG.")),
    "cloud": ((".........", "...GG....", "..GWWG...", ".GWWWWGG.", "GWWWWWWWG", "GWWWWWWWG", ".GGGGGGG."),
              (".........", "....GG...", "...GWWG..", "..GWWWWGG", ".GWWWWWWW", ".GWWWWWWW", "..GGGGGGG")),
    "fog": (("GGGGGGG..", ".........", "..GGGGGGG", ".........", "GGGGGGG..", ".........", "..GGGGG.."),
            ("..GGGGGGG", ".........", "GGGGGGG..", ".........", "..GGGGGGG", ".........", "GGGGG....")),
    "rain": (("..GWWG...", ".GWWWWGG.", "GWWWWWWWG", ".GGGGGGG.", "..B..B..B", ".........", ".B..B..B."),
             ("..GWWG...", ".GWWWWGG.", "GWWWWWWWG", ".GGGGGGG.", ".B..B..B.", ".........", "..B..B..B")),
    "snow": (("..GWWG...", ".GWWWWGG.", "GWWWWWWWG", ".GGGGGGG.", "..S...S..", ".........", "S...S...S"),
             ("..GWWG...", ".GWWWWGG.", "GWWWWWWWG", ".GGGGGGG.", "S...S...S", ".........", "..S...S..")),
    "storm": (("..DGGD...", ".DGGGGDD.", "DGGGGGGGD", ".DDDYDDD.", "...YY..B.", "....Y....", "...Y..B.."),
              ("..DGGD...", ".DGGGGDD.", "DGGGGGGGD", ".DDDDDDD.", ".......B.", ".B.......", "......B..")),
}
WEATHER_PAL = {"Y": (255, 200, 40), "M": (240, 230, 170), "S": (200, 230, 255), "W": (225, 228, 235),
               "G": (130, 136, 150), "D": (80, 84, 100), "B": (60, 150, 255)}
_weather_icon_cache = {}


def weather_icon(kind, frame=0, scale=1):
    key = (kind, frame % 2, scale)
    if key not in _weather_icon_cache:
        rows = WEATHER_ICONS[kind][frame % 2]
        s = pygame.Surface((9, 7), pygame.SRCALPHA)
        for y, row in enumerate(rows):
            for x, c in enumerate(row):
                if c in WEATHER_PAL:
                    s.set_at((x, y), WEATHER_PAL[c])
        if scale > 1:
            s = pygame.transform.scale(s, (9 * scale, 7 * scale))
        _weather_icon_cache[key] = s
    return _weather_icon_cache[key]


def draw_weather(led, x, y, align="left", t=0.0, color=None, scale=1):
    """Weather icon + temperature ("[icon] 58F") at (x, y), 7*scale px tall. Returns its
    width, 0 when there's no fresh weather (nothing is drawn)."""
    cur = weather.get() if WEATHER else None
    if not cur:
        return 0
    text = f"{round(cur['temp'])}{'C' if USE_METRIC else 'F'}"
    k = scale
    tw = led.text_width(text, k)
    w = (9 + 3) * k + tw                               # icon, gap, number + unit
    if align == "center":
        x -= w // 2
    elif align == "right":
        x -= w
    kind = weather_kind(cur["code"], cur["day"])
    led.blit_top(weather_icon(kind, int(t * 2), k), x, y, key=("wx", kind, int(t * 2) % 2, k))
    led.text(text, x + 12 * k, y, color or WHITE, scale=k)
    return w


# --------------------------- logos ----------------------------
_logo_cache = {}


def _is_airline_code(code):
    return len(code) == 3 and code.isalpha()


def load_logo(code, box=None):
    """Return (LED-sized logo surface, main colour) for an ICAO airline code,
    or (None, None) if there is no logo file. Fits `box` (default LOGO_BOX). Cached."""
    box = box or LOGO_BOX
    if (code, box) in _logo_cache:
        return _logo_cache[code, box]
    result = (None, None)
    path = os.path.join(LOGO_DIR, f"{code}.png")
    if _is_airline_code(code) and os.path.isfile(path):
        try:
            result = _prepare_logo(pygame.image.load(path), box)
        except (pygame.error, ValueError):
            pass
    _logo_cache[code, box] = result
    return result


def _prepare_logo(img, logo_box=None):
    if pygame.display.get_surface():
        img = img.convert_alpha()
    elif img.get_bitsize() != 32:
        rgba = pygame.Surface(img.get_size(), pygame.SRCALPHA)
        rgba.blit(img, (0, 0))
        img = rgba
    # work on a smaller copy: fast, and plenty of detail for an LED board
    w, h = img.get_size()
    k = min(1.0, 200 / max(w, h))
    img = pygame.transform.smoothscale(img, (max(1, int(w * k)), max(1, int(h * k))))
    w, h = img.get_size()

    # images without transparency: treat the corner (background) colour as transparent
    corner = img.get_at((0, 0))
    if corner.a >= 250:                  # (smoothscale can leave an opaque image at 253)
        for y in range(h):
            for x in range(w):
                c = img.get_at((x, y))
                if abs(c.r - corner.r) + abs(c.g - corner.g) + abs(c.b - corner.b) < 60:
                    img.set_at((x, y), (0, 0, 0, 0))

    # trim empty padding, then fit into the logo box
    box = img.get_bounding_rect(min_alpha=40)
    if box.w == 0 or box.h == 0:
        return (None, None)
    img = img.subsurface(box).copy()
    bw, bh = logo_box or LOGO_BOX
    k = min(bw / box.w, bh / box.h)
    lw, lh = max(1, round(box.w * k)), max(1, round(box.h * k))
    img = pygame.transform.smoothscale(img, (lw, lh))

    # make it LED friendly: solid dots, dark ink lifted so it shows on black
    out = pygame.Surface((lw, lh), pygame.SRCALPHA)
    sat_sum, sat_n = [0, 0, 0], 0
    for y in range(lh):
        for x in range(lw):
            c = img.get_at((x, y))
            if c.a < 110:
                continue
            col = pygame.Color(c.r, c.g, c.b)
            hh, ss, vv, _ = col.hsva
            if vv < 45 and ss < 40:          # black / grey ink -> white
                col.hsva = (0, 0, 92, 100)
            elif vv < 80:                    # dark colour -> brighter version
                col.hsva = (hh, ss, 80 + vv / 5, 100)
                hh, ss, vv, _ = col.hsva
            if ss > 45 and vv > 50:
                sat_sum[0] += col.r; sat_sum[1] += col.g; sat_sum[2] += col.b; sat_n += 1
            out.set_at((x, y), (col.r, col.g, col.b, 255))

    main = None
    if sat_n:
        main = pygame.Color(*(v // sat_n for v in sat_sum))
        hh, ss, vv, _ = main.hsva
        main.hsva = (hh, min(100, ss + 10), max(vv, 90), 100)
        main = (main.r, main.g, main.b)
    return (out, main)


# -------------------------- screens ---------------------------
# Regional airlines fly under a bigger airline's name. The card then shows that
# airline's logo and colour, e.g. DELTA CONNECTION with SKYWEST beneath it. Operators
# that fly for several airlines (SkyWest, Republic) only get a brand when a route hook
# sets route["brand"] (the ICAO code of the airline selling the flight).
OPERATOR_BRANDS = {
    "QXE": "ASA", "ENY": "AAL", "PDT": "AAL", "JIA": "AAL", "EDV": "DAL", "GJS": "UAL",
    "ASH": "UAL", "CPZ": "DAL", "JZA": "ACA", "SLI": "AMX",
}


def flight_brand(f):
    """(brand, operator) ICAO codes; brand is None unless someone else flies it."""
    op = f.get("raw_callsign", "")[:3]
    brand = (f.get("route") or {}).get("brand") or OPERATOR_BRANDS.get(op)
    return (brand if brand and brand != op else None), op


def short_airline(name):
    """'SkyWest Airlines' -> 'SKYWEST', for the line under a brand."""
    name = clean(name).strip()
    for tail in (" AIRLINES", " AIRLINE", " AIR LINES", " AIRWAYS", " INC", " LLC"):
        name = name.removesuffix(tail)
    return name


def airline_color(f):
    code = airline_code(f)
    if code in AIRLINE_COLORS:
        return AIRLINE_COLORS[code]
    _, logo_color = load_logo(code)
    return logo_color or AMBER


def fmt_stats(f):
    if USE_METRIC:
        return (f"{round(f['alt'] * 0.3048):,}M",
                f"{round(f['gs'] * 1.852)}KMH",
                f"{f['dist'] * 1.609:.1f}KM")
    return (f"{int(f['alt']):,}FT",
            f"{round(f['gs'] * 1.15078)}MPH",
            f"{f['dist']:.1f}MI")


def draw_flight(led, f, i, n, t):
    led.clear()
    r = f.get("route") or {}
    color = airline_color(f)
    kind = aircraft_kind(f)

    # Header: airline logo (if we have one), callsign, airline name
    brand, op = flight_brand(f)
    bw, bh = LOGO_BOX
    # a wide logo (a word mark) may use all the room left of the callsign, up to half the width
    wide = min(GW // 2, GW - 3 - led.text_width(f["callsign"], 2) - 8)
    logo, _ = load_logo(brand or op, (max(bw, wide), bh))
    tx = 2
    if logo is not None:
        lw = max(bw, logo.get_width())
        # centred in the header row (above the rule at fy(30))
        led.blit_top(logo, 2 + (lw - logo.get_width()) // 2, (fy(30) + 1 - logo.get_height()) // 2)
        tx = 2 + lw + 5
    # callsign and airline name sit against the right edge, the logo on the left
    airline = r.get("airline") or f["reg"] or "UNKNOWN AIRLINE"
    if brand:        # brand under the callsign, the airline flying it beneath that
        led.text(f["callsign"], GW - 3, fy(1), color, scale=2, align="right", max_w=GW - tx - 3)
        led.text(BRAND_NAMES.get(brand, brand), GW - 3, fy(16), WHITE, align="right",
                 max_w=GW - tx - 3, scroll_t=t)
        operator = r.get("operator") or (r.get("airline") if not r.get("brand") else "")
        led.text(short_airline(operator) if operator else op, GW - 3, fy(23), GREY,
                 align="right", max_w=GW - tx - 3, scroll_t=t)
    else:
        led.text(f["callsign"], GW - 3, fy(3), color, scale=2, align="right", max_w=GW - tx - 3)
        led.text(airline, GW - 3, fy(20), WHITE, align="right", max_w=GW - tx - 3, scroll_t=t)
    led.hline(2, GW - 3, fy(30), RULE)

    # Route: FROM --- [plane icon] ---> TO
    y = fy(37)
    fw = led.text(r.get("from_code", "---"), 4, y, WHITE, scale=2)
    tw = led.text(r.get("to_code", "---"), GW - 4, y, WHITE, scale=2, align="right")
    x1, x2 = 4 + fw + 4, GW - 4 - tw - 4
    pw = SPRITE_W * 2
    px = (x1 + x2) // 2 - pw // 2
    rows = len(SPRITES[kind][0])
    led.sprite(kind, color, px, y + 7 - rows, frame=int(t * 6), scale=2)
    phase = int(t * 8) % 4
    d, a1, a2 = led.span(x1, px - 2)
    _, b1, b2 = led.span(px + pw + 2, x2 - 3)
    for x in list(range(a1, a2)) + list(range(b1, b2)):                  # marching dashes
        if (x - phase) % 4 < 2:
            d.fill(AMBER, (x, y + 6, 1, 2))
    for k in range(4):                   # arrow head
        pygame.draw.line(led.surf, AMBER, (x2 - 3 + k, y + 3 + k), (x2 - 3 + k, y + 10 - k))
    if r.get("from_code"):
        led.text(r.get("from_city", ""), 4, fy(57), GREY, max_w=GW // 2 - 10, scroll_t=t)
        led.text(r.get("to_city", ""), GW - 4, fy(57), GREY, align="right", max_w=GW // 2 - 10, scroll_t=t)
    else:
        led.text("NO ROUTE", GW // 2, fy(57), DIM, align="center")
    led.hline(2, GW - 3, fy(66), RULE)

    # Stats
    col = (GW - 4) // 3
    for k, (label, value, c) in enumerate(zip(("ALT", "SPD", "DIST"), fmt_stats(f),
                                              (GREEN, CYAN, PINK))):
        cx = 2 + col * k + col // 2
        led.text(label, cx, fy(70), DIM, align="center")
        led.text(value, cx, fy(79), c, align="center", max_w=col - 2)
    led.hline(2, GW - 3, fy(89), RULE)

    # Aircraft type
    typ = f["type"] or "AIRCRAFT TYPE UNKNOWN"
    if led.text_width(typ) <= GW - 8:
        led.text(typ, GW // 2, fy(93), AMBER, align="center")
    else:
        led.text(typ, 4, fy(93), AMBER, max_w=GW - 8, scroll_t=t)

    # page dots: which of the nearby flights this is
    if n > 1:
        led.page_dots(n, i, GW // 2, GH - 3)


def _project(lat, lon, cx, cy, radius):
    """lat/lon -> LED x/y on the radar (north up)."""
    dx = (lon - HOME_LON) * 60 * math.cos(math.radians(HOME_LAT))   # nautical miles
    dy = (lat - HOME_LAT) * 60
    return cx + dx / RADIUS_NM * radius, cy - dy / RADIUS_NM * radius


def _live_position(f, t):
    """Dead-reckon from the last fix so planes glide between 10 s updates."""
    lat, lon, trk = f["lat"], f["lon"], f.get("track")
    if trk is None or not f.get("gs"):
        return lat, lon
    dt = min(max(0.0, t - f.get("fix_time", t)), POLL_SECONDS * 3)
    nm = f["gs"] * dt / 3600
    lat += nm * math.cos(math.radians(trk)) / 60
    lon += nm * math.sin(math.radians(trk)) / (60 * math.cos(math.radians(lat)))
    return lat, lon


def draw_map(led, flights, page_i, n_pages, t):
    led.clear()
    R = GH // 2 - 4                         # radar fills the height, list on the right
    cx, cy = R + 3, GH // 2 - 1
    s = led.surf

    # range rings (dotted) + north marker
    for frac in (1 / 3, 2 / 3, 1.0):
        rr = R * frac
        steps = int(2 * math.pi * rr / 3)
        for k in range(steps):
            a = 2 * math.pi * k / steps
            s.set_at((round(cx + rr * math.cos(a)), round(cy + rr * math.sin(a))),
                     (52, 58, 76) if frac < 1 else (80, 86, 108))
    led.text("N", cx, cy - R - 3, GREY, align="center")
    reach_mi = RADIUS_NM * 1.15078          # outer ring = search radius (rings at 1/3, 2/3)
    led.text(f"{reach_mi:.0f}MI" if not USE_METRIC else f"{reach_mi * 1.609:.0f}KM",
             2, GH - 8, DIM)

    # radar sweep with a fading tail
    sweep = (t * 0.6) % (2 * math.pi)
    for k in range(10):
        a = sweep - k * 0.06
        shade = (0, max(30, 200 - k * 18), max(20, 90 - k * 7))
        pygame.draw.line(s, shade, (cx, cy), (round(cx + R * math.sin(a)), round(cy - R * math.cos(a))))

    # home
    pygame.draw.rect(s, WHITE if int(t * 2) % 2 else GREY, (cx - 1, cy - 1, 3, 3))

    # planes: trail, body, heading nose, number label
    s.set_clip(pygame.Rect(0, 0, cx + R + 2, GH))
    for num, f in enumerate(flights, 1):
        color = airline_color(f)
        for j, (la, lo) in enumerate(f.get("trail", [])[:-1]):
            tx, ty = _project(la, lo, cx, cy, R)
            fade = 0.35 + 0.55 * j / max(1, TRAIL_POINTS)
            s.set_at((round(tx), round(ty)), tuple(int(c * fade) for c in color))
        lat, lon = _live_position(f, t)
        x, y = _project(lat, lon, cx, cy, R)
        x, y = round(x), round(y)
        if f.get("track") is not None:
            a = math.radians(f["track"])
            for d in (2, 3, 4, 5):
                s.set_at((round(x + d * math.sin(a)), round(y - d * math.cos(a))), WHITE)
        pygame.draw.rect(s, color, (x - 1, y - 1, 3, 3))
        led.text(str(num), x + 3, y + 2, WHITE)
    s.set_clip(None)

    # side list: number, callsign (airline colour), altitude
    lx = cx + R + 6
    if not flights:
        led.text("NO", lx, GH // 2 - 13, DIM)
        led.text("TRAFFIC", lx, GH // 2 - 4, DIM)
    step = (GH - 4) // 6
    if flights:                                 # push the list against the right edge
        alts = [f"{round(f['alt'] * 0.3048)}M" if USE_METRIC else f"{int(f['alt'])}FT" for f in flights[:6]]
        widest = max(led.text_width(x) for x in [f["callsign"] for f in flights[:6]] + alts)
        lx = max(lx, GW - cols(3 + 7) - widest)
    for num, f in enumerate(flights[:6], 1):
        y = 2 + (num - 1) * step
        led.text(str(num), lx, y, WHITE)
        led.text(f["callsign"], lx + cols(7), y, airline_color(f), max_w=GW - lx - cols(8))
        alt = f"{round(f['alt'] * 0.3048)}M" if USE_METRIC else f"{int(f['alt'])}FT"
        led.text(alt, lx + cols(7), y + 8, GREY, max_w=GW - lx - cols(8))

    if n_pages > 1:
        led.page_dots(n_pages, page_i, lx + (GW - lx) // 2, GH - 3)




# ------------------------ idle screen -------------------------
_CLOCK_STARS = [((i * 53 + 17) % GW, (i * 29 + 7) % fy(34), i) for i in range(22)]


def draw_idle_clock(led, status, t):
    """Default idle screen: clock and date under a starry sky, a jet drifting across."""
    led.clear()
    s = led.surf
    for x, y, i in _CLOCK_STARS:                       # twinkling stars
        v = 40 + int(35 * (1 + math.sin(t * 1.5 + i * 1.7)) / 2)
        s.set_at((x, y), (v, v, v + 20))
    span = GW + SPRITE_W * 2 + 60                      # a jet with a contrail
    px = int(t * 7) % span - SPRITE_W * 2 - 20
    for k in range(1, 30):
        v = max(0, 70 - k * 2)
        s.set_at((px - k, 16 + (k // 9)), (v, v, v + 10))
    led.sprite("jet", GREY, px, 10, frame=int(t * 6))

    now = datetime.datetime.now()
    hhmm = now.strftime("%H:%M") if CLOCK_24H else now.strftime("%I:%M").lstrip("0")
    led.text(hhmm, GW // 2 - (0 if CLOCK_24H else 7), fy(40), WHITE, scale=3, align="center")
    if not CLOCK_24H:
        x = GW // 2 - 7 + len(hhmm) * 9 + 3
        led.text(now.strftime("%p"), x, fy(40) + 14, GREY)
    led.text(now.strftime("%A %b %d"), GW // 2, fy(72), AMBER, align="center")
    if draw_weather(led, GW // 2, fy(83), align="center", t=t, scale=2):
        if status != "ok":
            led.text(status, GW // 2, GH - 7, DIM, align="center", max_w=GW - 8, scroll_t=t)
        return
    led.text("NO PLANES OVERHEAD" if status == "ok" else status, GW // 2, fy(90),
             DIM, align="center", max_w=GW - 8, scroll_t=t)


IDLE_SCENES = (draw_idle_clock,)   # an add-on may replace this with its own scenes


def draw_idle(led, status, t):
    """No planes nearby: rotate through the idle scenes."""
    IDLE_SCENES[int(t // IDLE_SCENE_SECONDS) % len(IDLE_SCENES)](led, status, t)


# ------------------------- add-ons ----------------------------
# An optional add-on file, flightbox_personal.py next to this one, is executed inside
# this module's namespace (like an #include), so it can use everything above and
# override anything. It can:
#   - define its own UPPER_CASE settings (flightbox.local.json can override them too)
#   - replace IDLE_SCENES with its own scenes
#   - append extension objects to EXTENSIONS. Each may define:
#       start()       called once when the display starts (start threads here)
#       pages()       -> list of (draw(led, t), seconds) extra pages for the rotation
#       take_popup()  -> None, or (draw(led, t, elapsed), seconds, still_valid()) to
#                        take over the screen right now (a tap dismisses it)
#       asleep()      -> True to turn the screen off (cheap: called every frame)
EXTENSIONS = []
ADDON_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "flightbox_personal.py")
if os.path.isfile(ADDON_FILE):
    with open(ADDON_FILE) as _fh:
        exec(compile(_fh.read(), ADDON_FILE, "exec"), globals())
_apply_local_settings(warn=True)   # again, so add-on settings can be overridden too


# --------------------------- main -----------------------------
_backlight = None    # the bl_power file, once found ("" = none / not writable)


def set_backlight(on):
    """Switch the panel's backlight, if it has one we may write (see docs/pi-setup.md)."""
    global _backlight
    if _backlight is None:
        d = BACKLIGHT_DIR
        if d == "auto":
            try:
                d = os.path.join("/sys/class/backlight", sorted(os.listdir("/sys/class/backlight"))[0])
            except (OSError, IndexError):
                d = ""
        _backlight = os.path.join(d, "bl_power") if d else ""
    if not _backlight:
        return
    try:
        with open(_backlight, "w") as fh:
            fh.write("0" if on else "1")
    except OSError as e:
        print(f"backlight: {e!r}; sleeping as a black screen instead")
        _backlight = ""


def page_keys(pages):
    """A stable name for each rotation page: the flight's hex for a card, else kind + index."""
    out, n = [], {}
    for kind, obj, _ in pages:
        if kind == "card":
            out.append(("card", obj.get("hex") or obj.get("callsign")))
        else:
            n[kind] = n.get(kind, -1) + 1
            out.append((kind, n[kind]))
    return out


def main():
    pygame.init()
    flags = pygame.FULLSCREEN if FULLSCREEN else 0
    screen = pygame.display.set_mode((SCREEN_W, SCREEN_H), flags)
    pygame.display.set_caption("FlightBox")
    pygame.mouse.set_visible(not FULLSCREEN)

    led = LED()
    mask = make_grid_mask()
    ox, oy = (SCREEN_W - DRAW_W) // 2, (SCREEN_H - GH * LED_PITCH) // 2

    feed = Feed()
    threading.Thread(target=feed.run, daemon=True).start()
    if WEATHER:
        threading.Thread(target=weather.run, daemon=True).start()
    for ext in EXTENSIONS:
        if hasattr(ext, "start"):
            ext.start()

    idx, page_start = 0, time.time()
    idle_turn, idle_for = -1, None   # idle scene shown, and the page_start it was picked for
    shown = None                     # which page is up (see page_key), so it survives list changes
    popup = None                     # (draw, seconds, still_valid, started) while one takes over
    press_at = None                  # when the current touch started, while held
    holders = [e for e in EXTENSIONS if hasattr(e, "long_press")]
    sleepers = [e for e in EXTENSIONS if hasattr(e, "asleep")]
    dark, woke_at = False, 0.0       # screen off (an add-on's asleep()); last wake-up tap
    clock = pygame.time.Clock()
    while True:
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT or (ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE):
                pygame.quit()
                return
            if ev.type == pygame.MOUSEBUTTONDOWN and dark:
                woke_at = time.time()              # a tap on a dark screen only wakes it
            elif ev.type == pygame.MOUSEBUTTONDOWN:  # touch arrives as a mouse click
                if popup and hasattr(popup[0], "on_tap"):
                    popup[0].on_tap()              # the pop-up handles taps itself
                elif popup and getattr(popup[0], "sticky", False):
                    pass                           # a sticky pop-up can't be tapped away
                elif popup:
                    popup = None                   # tap dismisses a pop-up
                else:
                    idx += 1 if ev.pos[0] > SCREEN_W // 2 else -1
                    shown = None                   # tapped: go by idx, not the page shown
                page_start = press_at = time.time()
            elif ev.type == pygame.MOUSEBUTTONUP:
                press_at = None

        with feed.lock:
            flights, status = list(feed.flights), feed.status
        t = time.time()
        if press_at and not pygame.mouse.get_pressed()[0]:
            press_at = None                        # release we didn't get an event for
        if press_at and popup and getattr(popup[0], "sticky", False):
            press_at = None                        # no long press over a sticky pop-up
        if press_at and t - press_at >= LONG_PRESS_SECONDS:
            press_at = None
            for ext in holders:
                new = ext.long_press()
                if new:
                    popup = (*new, t)
        # a sticky pop-up (draw.sticky = True) plays to the end: others wait their turn
        for ext in [] if popup and getattr(popup[0], "sticky", False) else EXTENSIONS:
            new = ext.take_popup() if hasattr(ext, "take_popup") else None
            if new:
                popup = (*new, t)
        if popup and (t - popup[3] > popup[1] or not popup[2]()):
            popup, page_start = None, t            # pop-up over, or no longer valid
        extra = [p for ext in EXTENSIONS if hasattr(ext, "pages") for p in ext.pages()]

        sleep = (t - woke_at > SLEEP_WAKE_SECONDS and any(e.asleep() for e in sleepers)
                 and not (popup and (SLEEP_POPUPS_WAKE or getattr(popup[0], "sticky", False))))
        if sleep:                                  # screen off: a black frame, backlight off
            if not dark:
                dark, press_at = True, None
                screen.fill((0, 0, 0))
                pygame.display.flip()
                set_backlight(False)
            clock.tick(4)                          # still listen for taps, cheaply
            continue
        if dark:
            dark, page_start = False, t
            set_backlight(True)

        if popup:
            popup[0](led, t, t - popup[3])
        elif not flights and not extra:
            draw_idle(led, status, t)              # nothing to show: idle scenes only
        else:
            # rotation: flight cards, radar map, add-on pages, one idle scene
            pages = [("card", f, ROTATE_SECONDS) for f in flights]
            if flights and MAP_PAGE:
                pages.append(("map", None, ROTATE_SECONDS))
            pages += [("extra", draw, secs) for draw, secs in extra]
            if IDLE_IN_ROTATION or not flights:
                pages.append(("idle", None, IDLE_PAGE_SECONDS if flights else IDLE_SCENE_SECONDS))
            # Planes come and go between polls, which shifts the list: stay on the page that
            # is up (not its old position), and only start over if that page is gone.
            keys = page_keys(pages)
            if shown in keys:
                idx = keys.index(shown)
            elif shown is not None:
                page_start = t                     # its plane left: what's there now, from the start
            idx %= len(pages)
            if t - page_start > pages[idx][2]:
                idx = (idx + 1) % len(pages)
                page_start = t
            shown = keys[idx]
            kind, obj, _ = pages[idx]
            if kind == "card":
                draw_flight(led, obj, idx, len(pages), t)
            elif kind == "map":
                draw_map(led, flights, idx, len(pages), t)
            elif kind == "extra":
                obj(led, t - page_start)           # seconds since this page appeared
            else:
                if idle_for != page_start:         # just arrived: next scene, from its start
                    idle_turn = (idle_turn + 1) % len(IDLE_SCENES)
                    idle_for = page_start
                IDLE_SCENES[idle_turn](led, status, t - page_start)
        if press_at and holders and t - press_at > 1:  # holding: bar fills along the bottom
            frac = min(1, (t - press_at) / LONG_PRESS_SECONDS)
            led.surf.fill(AMBER, (0, GH - 2, int(GW * frac), 2))

        screen.fill((0, 0, 0))
        screen.blit(pygame.transform.scale(led.frame(), (DRAW_W, GH * LED_PITCH)), (ox, oy))
        screen.blit(mask, (ox, oy))
        for fn in led.hires:                        # smooth pictures over the LED grid
            fn(screen, pygame.Rect(ox, oy, DRAW_W, GH * LED_PITCH))
        led.hires = []
        pygame.display.flip()
        clock.tick(15)


if __name__ == "__main__":
    main()
