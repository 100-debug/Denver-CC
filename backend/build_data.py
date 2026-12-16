#!/usr/bin/env python3
"""
Denver Group Rides - data builder
=================================
Builds the four JSON files the frontend reads (same formats as boulderrides.cc):

    data/club_rides.json        upcoming group rides with routes
    data/races.json             upcoming races & events
    data/weather.json           daily forecast for downtown Denver
    data/detailed_weather.json  forecast along the route for rides with a known pace

Sources
    Ride with GPS   public club/organization event pages (no credentials needed)
    Meetup          public group calendars (iCal) + the event page for the meeting point
    Event calendars WordPress "The Events Calendar" sites (e.g. Bicycle Colorado)
    Strava          club group events (needs STRAVA_CLIENT_ID / STRAVA_CLIENT_SECRET /
                    STRAVA_REFRESH_TOKEN in the environment; skipped when absent)
    Boulder feed    the public boulderrides.cc data branch, merged in as-is
    BikeReg         public event search API
    NWS             api.weather.gov forecasts
    OpenStreetMap   Overpass API, paved/unpaved tagging for routes without surface data

Python 3.9+, standard library only.

    python3 backend/build_data.py                 # build everything into ./data
    python3 backend/build_data.py --only rides    # rides | races | weather | detailed
"""

import argparse
import datetime as dt
import hashlib
import html
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TZ = ZoneInfo("America/Denver")
USER_AGENT = os.environ.get(
    "RIDES_USER_AGENT", "denver-group-rides/1.0 (community ride map; github.com/100-debug/Denver-CC)"
)
MI_PER_M = 1 / 1609.344
FT_PER_M = 3.28084
MAX_ROUTE_POINTS = 2000
REQUEST_PAUSE_S = 0.35  # be polite to the upstream services

_log_lines = []


def log(msg):
    print(msg, flush=True)
    _log_lines.append(msg)


# --------------------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------------------
class HttpError(Exception):
    def __init__(self, url, status, body=""):
        super().__init__(f"HTTP {status} for {url}")
        self.status = status
        self.body = body


def http_get(url, headers=None, data=None, timeout=45, retries=3, raw=False):
    """GET (or POST when data is given). Returns parsed JSON, or bytes when raw=True."""
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    hdrs.update(headers or {})
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=hdrs, data=data)
            with urllib.request.urlopen(req, timeout=timeout) as res:
                body = res.read()
            time.sleep(REQUEST_PAUSE_S)
            return body if raw else json.loads(body.decode("utf-8"))
        except urllib.error.HTTPError as e:
            # 4xx (other than 429) will not get better with a retry
            if 400 <= e.code < 500 and e.code != 429:
                raise HttpError(url, e.code, e.read()[:300].decode("utf-8", "replace"))
            last = HttpError(url, e.code)
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as e:
            last = e
        time.sleep(2 * (attempt + 1))
    raise last if isinstance(last, Exception) else RuntimeError(f"request failed: {url}")


# --------------------------------------------------------------------------------------
# Geometry helpers
# --------------------------------------------------------------------------------------
def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def miles_between(a, b):
    return haversine_m(a[0], a[1], b[0], b[1]) * MI_PER_M


def cumulative_m(points):
    """Cumulative distance (m) along [[lat, lng, ...], ...]."""
    out, total = [0.0], 0.0
    for i in range(1, len(points)):
        total += haversine_m(points[i - 1][0], points[i - 1][1], points[i][0], points[i][1])
        out.append(total)
    return out


def thin_route(points, limit=MAX_ROUTE_POINTS):
    """Evenly thins a long route, always keeping the ends and every surface change."""
    n = len(points)
    if n <= limit:
        return points
    step = math.ceil(n / limit)
    keep = []
    for i, p in enumerate(points):
        change = i > 0 and p[3] != points[i - 1][3]
        if i % step == 0 or i == n - 1 or change:
            keep.append(p)
    return keep


def decode_polyline(s, precision=5):
    """Google encoded polyline -> [[lat, lng], ...]."""
    coords, idx, lat, lng, factor = [], 0, 0, 0, 10 ** precision
    while idx < len(s):
        for which in (0, 1):
            shift = result = 0
            while True:
                b = ord(s[idx]) - 63
                idx += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if which == 0:
                lat += delta
            else:
                lng += delta
        coords.append([lat / factor, lng / factor])
    return coords


# --------------------------------------------------------------------------------------
# Time helpers
# --------------------------------------------------------------------------------------
def now_local():
    return dt.datetime.now(TZ)


def date_window(days):
    """(first_date, last_date) inclusive, local time: today .. today + days - 1."""
    today = now_local().date()
    return today, today + dt.timedelta(days=days - 1)


def parse_iso(s):
    value = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("missing UTC offset")
    return value


def fmt_ride_date(d):
    return d.astimezone(TZ).strftime("%Y-%m-%d %H:%M")


def ride_start(ride):
    """Keep the original UTC offset through the repeated hour in Denver."""
    wall = dt.datetime.strptime(ride["date"], "%Y-%m-%d %H:%M")
    if ride.get("starts_at"):
        instant = parse_iso(ride["starts_at"])
    else:
        instant = wall.replace(tzinfo=TZ)
    local = dt.datetime.fromtimestamp(instant.timestamp(), TZ)
    if fmt_ride_date(local) != ride["date"]:
        raise ValueError("invalid Denver start")
    return local


# --------------------------------------------------------------------------------------
# Paved / unpaved
# --------------------------------------------------------------------------------------
# Ride with GPS tags every track point with a surface id "S". The ids are not publicly
# documented; the ranges below are inferred and then VERIFIED per route against the
# route's own published `unpaved_pct` (see rwgps_surfaces). If they disagree, the route
# is left untagged (null) and handed to the OpenStreetMap classifier instead.
def _rwgps_surface_tag(s):
    if s is None or s in (0, 95, 99):
        return None  # unknown
    if 1 <= s <= 49:
        return 1  # paved family
    if 50 <= s <= 94:
        return 0  # unpaved family
    return None


def rwgps_surfaces(track_points, unpaved_pct):
    """Returns a per-point list of 1 (paved) / 0 (unpaved), or None if not trustworthy."""
    tags = [_rwgps_surface_tag(p.get("S")) for p in track_points]
    known = [t for t in tags if t is not None]
    if not known or len(known) < 0.5 * len(tags):
        return None
    # fill unknowns from the previous known point (then the next, for a leading gap)
    last = None
    for i, t in enumerate(tags):
        if t is None:
            tags[i] = last
        else:
            last = t
    nxt = None
    for i in range(len(tags) - 1, -1, -1):
        if tags[i] is None:
            tags[i] = nxt if nxt is not None else 1
        else:
            nxt = tags[i]
    if unpaved_pct is not None:
        # distance-weighted share of unpaved points vs. what Ride with GPS reports
        d = [p.get("d") or 0.0 for p in track_points]
        total = (d[-1] - d[0]) or 1.0
        unpaved = sum((d[i] - d[i - 1]) for i in range(1, len(d)) if tags[i] == 0)
        if abs(100.0 * unpaved / total - float(unpaved_pct)) > 15:
            return None
    return tags


UNPAVED_OSM = (
    "unpaved|gravel|fine_gravel|compacted|dirt|earth|ground|grass|sand|mud|pebblestone|"
    "rock|woodchips|soil"
)
_overpass_down = False
_overpass_failures = 0
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]


def osm_surfaces(latlngs, snap_m=14.0):
    """
    Tags each [lat, lng] as 1 (paved) or 0 (unpaved) from OpenStreetMap: a point is
    unpaved when it lies within snap_m of a way whose surface (or tracktype) is unpaved.
    Returns None when the Overpass API cannot be reached.
    """
    if not latlngs:
        return None
    lats = [p[0] for p in latlngs]
    lngs = [p[1] for p in latlngs]
    pad = 0.002
    bbox = f"{min(lats) - pad},{min(lngs) - pad},{max(lats) + pad},{max(lngs) + pad}"
    query = (
        f"[out:json][timeout:90];("
        f'way["highway"]["surface"~"^({UNPAVED_OSM})$"]({bbox});'
        f'way["highway"="track"][!"surface"]({bbox});'
        f");out geom;"
    )
    global _overpass_down, _overpass_failures
    if _overpass_down:
        return None
    data = None
    time.sleep(6)  # the public Overpass servers throttle back-to-back queries
    for base in OVERPASS_URLS:
        try:
            data = http_get(base, data=urllib.parse.urlencode({"data": query}).encode(), timeout=45, retries=1)
            break
        except Exception:  # noqa: BLE001 - any failure -> try the next mirror
            log("    Overpass mirror unavailable")
    if data is None:
        # Both mirrors failed. After two such failures in a row, stop asking for the rest of
        # this run so it cannot stall; untagged routes are retried on the next run.
        _overpass_failures += 1
        if _overpass_failures >= 2:
            _overpass_down = True
            log("    OpenStreetMap surface lookup unavailable - remaining routes are left untagged this run")
        return None
    _overpass_failures = 0

    lat0 = (min(lats) + max(lats)) / 2
    m_lat, m_lng = 111320.0, 111320.0 * math.cos(math.radians(lat0))
    cell = snap_m

    def key(lat, lng):
        return (int(lat * m_lat // cell), int(lng * m_lng // cell))

    # spatial hash of unpaved ways, densified so consecutive samples are < cell apart
    grid = {}
    for el in data.get("elements", []):
        geom = el.get("geometry") or []
        for a, b in zip(geom, geom[1:]):
            seg = haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])
            steps = max(1, int(seg // (cell / 2)))
            for k in range(steps + 1):
                t = k / steps
                la, lo = a["lat"] + (b["lat"] - a["lat"]) * t, a["lon"] + (b["lon"] - a["lon"]) * t
                grid.setdefault(key(la, lo), []).append((la, lo))

    out = []
    for la, lo in latlngs:
        kx, ky = key(la, lo)
        hit = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for qa, qo in grid.get((kx + dx, ky + dy), ()):
                    if haversine_m(la, lo, qa, qo) <= snap_m:
                        hit = True
                        break
                if hit:
                    break
            if hit:
                break
        out.append(0 if hit else 1)
    return out


# --------------------------------------------------------------------------------------
# Ride assembly shared by all sources
# --------------------------------------------------------------------------------------
PACE_RE = re.compile(r"(\d{1,2}(?:\.\d)?)\s*(?:-|–|to)\s*(\d{1,2}(?:\.\d)?)\s*mph|(\d{1,2}(?:\.\d)?)\s*mph", re.I)


def pace_from_text(text):
    """Average speed (mph) when the organizer states exactly one pace, else None."""
    found = set()
    for lo, hi, single in PACE_RE.findall(text or ""):
        v = (float(lo) + float(hi)) / 2 if lo else float(single)
        if 6 <= v <= 30:
            found.add(round(v, 1))
    return found.pop() if len(found) == 1 else None


COLORADO_BBOX = (36.99, -109.06, 41.01, -102.04)  # south, west, north, east


def region_for(start, cfg):
    """
    Area a ride belongs to, decided by where it STARTS (not by where its club is based):
    the nearest city region within that region's radius, otherwise "mountains" for
    anything else in Colorado west of the Front Range foothills. None = outside coverage.
    """
    lat, lng = start[0], start[1]
    s, w, n, e = COLORADO_BBOX
    if not (s <= lat <= n and w <= lng <= e):
        return None
    best, best_mi = None, None
    for key, reg in cfg["regions"].items():
        if not reg.get("center"):
            continue
        mi = miles_between(reg["center"], start)
        if mi <= reg.get("radius_mi", 30) and (best_mi is None or mi < best_mi):
            best, best_mi = key, mi
    if best and lng > cfg.get("mountain_line_lng", -105.6):
        return best
    if lng <= cfg.get("mountain_edge_lng", -105.2):
        return "mountains"
    return best


def in_range(club, start, cfg):
    """A ride is kept when it starts inside the coverage area."""
    return region_for(start, cfg) is not None


PHONE_RE = re.compile(r"(?<!\w)(?:\+?1[-. ]?)?\(?\d{3}\)?[-. ]?\d{3}[-. ]?\d{4}\b")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
RWGPS_ROUTE_LINK = re.compile(r"ridewithgps\.com/routes/(\d+)")


URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")
SIGNUP_HOSTS = re.compile(r"eventbrite\.|bikereg\.com|runsignup\.com|signupgenius\.com|ticketleap\.|tix\.|humanitix\.", re.I)
WAIVER_WORDS = re.compile(r"waiver", re.I)
SIGNUP_WORDS = re.compile(r"\bregist(er|ration)\b|\bsign[- ]?up\b|\brsvp\b|\btickets?\b|\breserve (a|your) spot\b", re.I)


def public_url(value):
    """Keep ordinary event links, never publish credentials or signed access links."""
    if not isinstance(value, str):
        return False
    try:
        url = urllib.parse.urlsplit(value)
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
            return False
    except ValueError:
        return False
    for params in (url.query, url.fragment.split("?", 1)[-1]):
        for key, _ in urllib.parse.parse_qsl(params, keep_blank_values=True):
            if key.lower().replace("-", "_") in {
                    "token", "access_token", "refresh_token", "id_token", "api_key", "apikey",
                    "password", "signature", "x_amz_signature", "auth_token", "client_secret"}:
                return False
    return True


def signup_link(text):
    """
    A registration or waiver link the organizer put in the event description, as
    (url, label), or (None, None). A link only counts when the words right before it
    (or the site it points to) say it is for signing up, registering or a waiver.
    """
    raw = html.unescape(text or "")
    found = None
    for m in URL_RE.finditer(raw):
        url = m.group(0).rstrip(".,;:!?")
        if not public_url(url):
            continue
        before = raw[max(0, m.start() - 90):m.start()]
        # only the sentence the link sits in
        before = re.split(r"[.!?]\s|\n\s*\n", before)[-1]
        if WAIVER_WORDS.search(before) or "waiver" in url.lower():
            return url, "Sign the waiver"
        if found is None and (SIGNUP_WORDS.search(before) or SIGNUP_HOSTS.search(url)):
            found = (url, "Register")
    return found or (None, None)


def clean_text(text, limit=600):
    """Plain text from an event description: no HTML/markdown links, no phone numbers or emails."""
    t = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    t = re.sub(r"\[([^\]]*)\]\((https?://[^)]+)\)", r"\1", t)      # [label](url) -> label
    t = re.sub(r"https?://\S+", "", t)
    t = PHONE_RE.sub("[phone on event page]", t)
    t = EMAIL_RE.sub("[email on event page]", t)
    t = re.sub(r"[*_#>\\]+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0] + "…"
    return t


def ride_type_for(title, desc, unpaved_pct):
    """
    road / gravel / mtb, only on firm evidence: the event TITLE says so, or the route's
    measured surface does. Descriptions are too loose ("road conditions", "some gravel").
    """
    t = (title or "").lower()
    if re.search(r"\bmtb\b|mountain bik|singletrack|single track|fat ?bike|enduro", t):
        return "mtb"
    if "gravel" in t or (unpaved_pct is not None and unpaved_pct >= 20):
        return "gravel"
    if re.search(r"\broad\b", t) or (unpaved_pct is not None and unpaved_pct < 5):
        return "road"
    return None


def route_metrics(route):
    """(distance_m, unpaved_pct) measured from the route geometry itself."""
    if not route or len(route) < 2:
        return None, None
    cum = cumulative_m(route)
    total = cum[-1]
    tagged = [p[3] for p in route if len(p) > 3 and p[3] is not None]
    pct = None
    if total > 0 and len(tagged) >= 0.8 * len(route):
        unpaved = sum(cum[i] - cum[i - 1] for i in range(1, len(route)) if route[i][3] == 0)
        pct = int(round(100 * unpaved / total))
    return total, pct


def ride_id(url, route_id, date):
    return hashlib.sha1(f"{url}|{route_id}|{date}".encode()).hexdigest()[:10]


def make_ride(source, club, title, start_dt, url, start, route_id, dist_m, gain_m, route, speed,
              desc="", place=None, address=None):
    local = start_dt.astimezone(TZ)
    return {
        "id": ride_id(url, route_id, local.isoformat() if local.fold else fmt_ride_date(local)),
        "source": source,
        "club_id": club.get("id") if isinstance(club.get("id"), int) else None,
        "club_name": club["name"],
        "region": club.get("region"),  # replaced by the geographic region in finish_ride()
        "description": clean_text(desc),
        "signup_url": signup_link(desc)[0],
        "signup_label": signup_link(desc)[1],
        "start_name": (place or "").strip() or None,
        "start_address": (address or "").strip() or None,
        "title": title.strip(),
        "date": fmt_ride_date(start_dt),
        "starts_at": local.isoformat(),
        "url": url,
        "starting_location": [round(start[0], 5), round(start[1], 5)],
        "women_only": bool(club.get("women_only", False)),
        "route_id": route_id,
        "dist_mi": round(dist_m * MI_PER_M, 1) if dist_m is not None else None,
        "elev_gain_ft": int(round(gain_m * FT_PER_M)) if gain_m is not None else None,
        "route": route,
        "_speed_mph": speed,  # internal: stripped before writing club_rides.json
    }


# --------------------------------------------------------------------------------------
# Ride with GPS (public JSON, no credentials)
# --------------------------------------------------------------------------------------
RWGPS = "https://ridewithgps.com"


def rwgps_route(route_id, cache):
    if route_id in cache:
        return cache[route_id]
    try:
        r = http_get(f"{RWGPS}/routes/{route_id}.json")
    except (HttpError, OSError, ValueError):
        log("    Ride with GPS route unavailable")
        cache[route_id] = None
        return None
    if not isinstance(r, dict) or private_record(r):
        cache[route_id] = None
        return None
    r = r.get("route", r)
    if not isinstance(r, dict) or private_record(r):
        cache[route_id] = None
        return None
    tps = [p for p in r.get("track_points", []) if "x" in p and "y" in p]
    if len(tps) < 2:
        cache[route_id] = None
        return None
    surf = rwgps_surfaces(tps, r.get("unpaved_pct"))
    pts = [
        [round(p["y"], 5), round(p["x"], 5), int(round(p["e"])) if p.get("e") is not None else None,
         surf[i] if surf else None]
        for i, p in enumerate(tps)
    ]
    out = {
        "name": r.get("name") or "",
        "distance": r.get("distance"),
        "gain": r.get("elevation_gain"),
        "points": pts,
        "needs_osm": surf is None,
    }
    cache[route_id] = out
    return out


def fetch_rwgps_club(club, cfg, first, last, route_cache):
    rides = []
    param = "club_id" if club.get("rwgps_kind") == "club" else "organization_id"
    listing = http_get(f"{RWGPS}/events.json?{param}={club['id']}")
    items = []
    for g in records(listing, "groups"):
        if not isinstance(g.get("name"), str):
            raise ValueError("invalid event group")
        if g.get("name") in ("Current", "Upcoming"):
            items += records(g, "items", on_cancel=lambda it: withdraw(
                club, f"{RWGPS}/events/{int(str(it['slug']).split('-')[0])}"))
    for it in items:
        start_dt = parse_iso(it["starts_at"]).astimezone(TZ)
        if not (first <= start_dt.date() <= last):
            continue
        ev_id = int(str(it["slug"]).split("-")[0])
        ev = http_get(f"{RWGPS}/events/{ev_id}.json")["event"]
        if private_record(ev) or cancelled(ev):
            withdraw(club, f"{RWGPS}/events/{ev_id}")
            continue
        if not any(key in ev for key in ("routes", "computed_lat", "computed_lng")):
            raise ValueError("invalid event details")
        routes = records(ev["routes"]) if ev.get("routes") is not None else []
        meetup = [ev.get("computed_lat"), ev.get("computed_lng")]
        speed = pace_from_text(ev.get("desc")) or club.get("avg_speed_mph")
        before = len(rides)
        for rt in routes:
            if private_record(rt):
                continue
            r = rwgps_route(rt["id"], route_cache)
            if not r:
                continue
            start = meetup if None not in meetup else r["points"][0][:2]
            if not in_range(club, start, cfg):
                log(f"    {it['name']}: starts outside the coverage area - skipped")
                continue
            title = it["name"] if len(routes) == 1 else f"{it['name']} | {r['name']}"
            rides.append(make_ride(
                "Ride with GPS", club, title, start_dt, f"{RWGPS}/events/{ev_id}", start,
                rt["id"], r["distance"], r["gain"], r["points"], speed,
                desc=ev.get("desc"), address=ev.get("location"),
            ))
        # A private, unreadable or missing route must not hide a public meeting point.
        if len(rides) == before and None not in meetup and in_range(club, meetup, cfg):
            rides.append(make_ride(
                "Ride with GPS", club, it["name"], start_dt, f"{RWGPS}/events/{ev_id}", meetup,
                None, None, None, [], speed, desc=ev.get("desc"), address=ev.get("location"),
            ))
    return rides


# --------------------------------------------------------------------------------------
# Strava (needs API credentials)
# --------------------------------------------------------------------------------------
STRAVA_API = "https://www.strava.com/api/v3"
CYCLING_TYPES = {"Ride", "GravelRide", "MountainBikeRide", "EBikeRide", "EMountainBikeRide", "VirtualRide", "Handcycle", "Velomobile"}


def strava_token():
    cid, sec, ref = (os.environ.get(k) for k in ("STRAVA_CLIENT_ID", "STRAVA_CLIENT_SECRET", "STRAVA_REFRESH_TOKEN"))
    if not (cid and sec and ref):
        return None
    body = urllib.parse.urlencode({
        "client_id": cid, "client_secret": sec, "grant_type": "refresh_token", "refresh_token": ref,
    }).encode()
    tok = http_get("https://www.strava.com/oauth/token", data=body)
    return tok["access_token"]


def strava_route(route_id, auth, cache, previous=None):
    """
    Check visibility once per route per build, including routes with cached geometry.
    Reuse the GPX between nightly refreshes only when metadata still permits it.
    """
    if route_id in cache:
        return cache[route_id]
    try:
        meta = http_get(f"{STRAVA_API}/routes/{route_id}", headers=auth)
    except (HttpError, OSError, ValueError):
        log("    Strava route unavailable")
        cache[route_id] = None
        return None
    if not isinstance(meta, dict) or private_record(meta) or meta.get("private") is not False:
        cache[route_id] = None
        return None
    if previous and route_id in previous and now_local().hour != 3:
        cache[route_id] = previous[route_id]
        return cache[route_id]
    pts = []
    try:  # the GPX export carries elevation; the polyline does not
        gpx = http_get(f"{STRAVA_API}/routes/{route_id}/export_gpx", headers=auth, raw=True)
        for el in ET.fromstring(gpx).iter():
            if el.tag.endswith("trkpt") or el.tag.endswith("rtept"):
                ele = next((c.text for c in el if c.tag.endswith("ele")), None)
                pts.append([round(float(el.get("lat")), 5), round(float(el.get("lon")), 5),
                            int(round(float(ele))) if ele else None, None])
    except Exception:  # noqa: BLE001
        pts = []  # discard partially parsed tracks
        log("    Strava GPX unavailable, using polyline without elevation")
    if len(pts) < 2:
        line = (meta.get("map") or {}).get("polyline") or (meta.get("map") or {}).get("summary_polyline")
        pts = [[round(a, 5), round(b, 5), None, None] for a, b in decode_polyline(line)] if line else []
    if len(pts) < 2:
        cache[route_id] = None
        return None
    out = {"name": meta.get("name") or "", "distance": meta.get("distance"),
           "gain": meta.get("elevation_gain"), "points": pts, "needs_osm": True}
    cache[route_id] = out
    return out


def fetch_strava_club(club, cfg, first, last, auth, route_cache, previous=None):
    rides = []
    events = http_get(f"{STRAVA_API}/clubs/{club['id']}/group_events?upcoming=true&per_page=200", headers=auth)

    def event_url(ev):
        return f"https://www.strava.com/clubs/{club['id']}/group_events/{ev.get('id_str') or ev['id']}"

    events = records(events, on_cancel=lambda ev: withdraw(club, event_url(ev)))
    for ev in events:
        if ev.get("activity_type") and ev["activity_type"] not in CYCLING_TYPES:
            continue
        route = ev.get("route") or {}
        route_id = None if private_record(route) else route.get("id_str") or ev.get("route_id")
        if not isinstance(ev.get("upcoming_occurrences"), list):
            raise ValueError("invalid group event")
        for occ in ev["upcoming_occurrences"]:
            start_dt = parse_iso(occ).astimezone(TZ)
            if not (first <= start_dt.date() <= last):
                continue
            r = strava_route(str(route_id), auth, route_cache, previous) if route_id else None
            start = ev.get("start_latlng") or (r["points"][0][:2] if r else None)
            if not start or not in_range(club, start, cfg):
                continue
            url = event_url(ev)
            speed = pace_from_text(ev.get("description")) or club.get("avg_speed_mph")
            if r:
                ride = make_ride("Strava", club, ev.get("title") or "Group ride", start_dt, url, start,
                                 int(route_id), r["distance"], r["gain"], r["points"], speed,
                                 desc=ev.get("description"), address=ev.get("address"))
            else:  # no route attached (or not readable): listed as a start pin
                ride = make_ride("Strava", club, ev.get("title") or "Group ride", start_dt, url, start,
                                 None, None, None, [], speed,
                                 desc=ev.get("description"), address=ev.get("address"))
            ride["women_only"] = bool(ev.get("women_only")) or ride["women_only"]
            rides.append(ride)
    return rides


# --------------------------------------------------------------------------------------
# Shared by the calendar-style sources (Meetup, event calendars): these events carry a
# meeting point but usually no route. A Ride with GPS route link in the description is
# followed; otherwise the ride is listed as a start pin without a route.
# --------------------------------------------------------------------------------------
NOT_A_RIDE = re.compile(
    r"\b(meeting|happy hour|banquet|party|potluck|picnic|dinner|luncheon|volunteer|trail ?work|"
    r"clinic|class|workshop|webinar|fundraiser|gala|swap|movie|hike|run|ski|snowshoe)\b", re.I)
IS_A_RIDE = re.compile(r"\b(ride|rides|riding|mtb|gravel|cycling|bike|spin|climb|loop|century|paceline)\b", re.I)


def title_ok(club, title):
    """Optional per-source filter, e.g. "title_match": "^RIDE:" for calendars that label their rides."""
    pat = club.get("title_match")
    return not pat or bool(re.search(pat, title or "", re.I))


WEEKDAYS_ICAL = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


def ical_occurrences(ev, first, last):
    """
    Start times of an iCal event inside [first, last]. One-off events give at most one;
    weekly repeating events (RRULE:FREQ=WEEKLY, with BYDAY / INTERVAL / UNTIL / EXDATE) are
    expanded. Other repeat rules are not expanded: only their first date is used.
    """
    start = ical_start(ev)
    if not start or start.year < 2005:   # placeholder/corrupt start dates (e.g. 1970-01-01)
        return []
    rule = dict(kv.split("=", 1) for kv in (ev.get("RRULE") or "").split(";") if "=" in kv)
    if rule.get("FREQ") != "WEEKLY":
        return [start] if first <= start.date() <= last else []
    if "COUNT" in rule:   # a fixed number of repeats: too easy to get wrong, use the first date only
        return [start] if first <= start.date() <= last else []
    # An open-ended weekly series that nobody has touched in over a year may well be dead:
    # do not present it as a current ride.
    touched = start.date()
    m = re.match(r"(\d{8})", ev.get("LAST-MODIFIED", "") or "")
    if m:
        touched = max(touched, dt.datetime.strptime(m.group(1), "%Y%m%d").date())
    if (first - touched).days > 400:
        return []
    until = None
    if rule.get("UNTIL"):
        try:
            until = dt.datetime.strptime(rule["UNTIL"][:8], "%Y%m%d").date()
        except ValueError:
            until = None
    interval = int(rule.get("INTERVAL", "1") or 1)
    days = [WEEKDAYS_ICAL.index(d[-2:]) for d in rule.get("BYDAY", "").split(",") if d[-2:] in WEEKDAYS_ICAL]
    days = days or [start.weekday()]
    skipped = set(re.findall(r"(\d{8})", ev.get("EXDATE", "")))
    week0 = start.date() - dt.timedelta(days=start.weekday())
    out, day = [], max(first, start.date())
    while day <= last and (until is None or day <= until):
        weeks = ((day - dt.timedelta(days=day.weekday())) - week0).days // 7
        if day.weekday() in days and weeks % interval == 0 and day.strftime("%Y%m%d") not in skipped:
            out.append(dt.datetime.combine(day, start.timetz()).replace(tzinfo=None).replace(tzinfo=TZ))
        day += dt.timedelta(days=1)
    return out


def looks_like_ride(title, desc):
    if IS_A_RIDE.search(title or ""):
        return True
    if NOT_A_RIDE.search(title or ""):
        return False
    return bool(IS_A_RIDE.search(desc or ""))


def calendar_ride(source, club, title, start_dt, url, start, desc, place, address, route_cache):
    """Builds a ride from a calendar event; attaches a route when the description links one."""
    m = RWGPS_ROUTE_LINK.search(desc or "")
    r = rwgps_route(int(m.group(1)), route_cache) if m else None
    speed = pace_from_text(desc) or club.get("avg_speed_mph")
    if r:
        # keep the organizer's meeting point; the linked route only supplies the line
        return make_ride(source, club, title, start_dt, url, start, int(m.group(1)),
                         r["distance"], r["gain"], r["points"], speed, desc, place, address)
    return make_ride(source, club, title, start_dt, url, start, None, None, None, [], speed,
                     desc, place, address)


# ---- Meetup -----------------------------------------------------------------------------
def parse_ical(text):
    """Minimal iCalendar reader -> list of {SUMMARY, DTSTART, DESCRIPTION, URL, STATUS, LOCATION, GEO}."""
    text = re.sub(r"\r?\n[ \t]", "", text)  # unfold continuation lines
    events = []
    for block in text.split("BEGIN:VEVENT")[1:]:
        ev = {}
        for line in block.split("END:VEVENT")[0].splitlines():
            if ":" not in line:
                continue
            key, value = line.split(":", 1)
            name = key.split(";")[0].upper()
            value = (value.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",")
                     .replace("\\;", ";").replace("\\\\", "\\"))
            if name == "EXDATE" and name in ev:
                value = ev[name] + "," + value
            ev[name] = value
            if name in ("DTSTART", "RECURRENCE-ID"):
                tz = re.search(r"TZID=([^;:]+)", key)
                if name == "RECURRENCE-ID":
                    ev["_ORIGINAL_TZ"] = tz.group(1) if tz else None
                else:
                    ev["_TZID"] = tz.group(1) if tz else None
                    ev["_DATE_ONLY"] = "VALUE=DATE" in key.upper() and "T" not in value
        events.append(ev)
    return events


def ical_start(ev):
    """Timezone-aware start, or None for all-day / unparseable entries."""
    raw = ev.get("DTSTART", "")
    if ev.get("_DATE_ONLY") or "T" not in raw:
        return None
    try:
        if raw.endswith("Z"):
            return dt.datetime.strptime(raw, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc).astimezone(TZ)
        naive = dt.datetime.strptime(raw[:15], "%Y%m%dT%H%M%S")
        return naive.replace(tzinfo=ZoneInfo(ev.get("_TZID") or "America/Denver")).astimezone(TZ)
    except (ValueError, KeyError):
        return None


def _find_venue(node, venue_field=False):
    """Accept only disclosed venues, never incidental profile coordinates."""
    if isinstance(node, dict):
        if private_record(node):
            return None
        lat, lng = node.get("lat"), node.get("lng", node.get("lon"))
        if ((venue_field or node.get("__typename") == "Venue") and finite(lat) and finite(lng)
                and (lat or lng) and node.get("name")):
            return node
        for key, v in node.items():
            hit = _find_venue(v, key == "venue")
            if hit:
                return hit
    elif isinstance(node, list):
        for v in node:
            hit = _find_venue(v)
            if hit:
                return hit
    return None


def meetup_venue(url):
    page = http_get(url, headers={"Accept": "text/html"}, raw=True).decode("utf-8", "replace")
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        return None
    return _find_venue(json.loads(m.group(1)))


def fetch_meetup_group(club, cfg, first, last, route_cache):
    rides = []
    text = http_get(f"https://www.meetup.com/{club['id']}/events/ical/",
                    headers={"Accept": "text/calendar"}, raw=True).decode("utf-8", "replace")
    seen = set()
    for ev in calendar_events(text, club):
        start_dt = ical_start(ev)
        url = ev.get("URL")
        if not start_dt or not (first <= start_dt.date() <= last):
            continue
        if not url:
            raise ValueError("invalid Meetup event")
        if url in seen:
            continue
        seen.add(url)
        title = (ev.get("SUMMARY") or "").strip()
        desc = ev.get("DESCRIPTION") or ""
        if desc.startswith(club["name"]):          # Meetup prefixes the group name
            desc = desc[len(club["name"]):]
        if not title or re.search(r"\bcancel", title, re.I) or not looks_like_ride(title, desc):
            continue
        venue = meetup_venue(url)
        if not venue:
            withdraw(club, url)
            log("    No public Meetup venue - skipped")
            continue
        start = [float(venue["lat"]), float(venue.get("lng", venue.get("lon")))]
        if not in_range(club, start, cfg):
            continue
        address = ", ".join(x for x in (venue.get("address"), venue.get("city"), venue.get("state")) if x)
        rides.append(calendar_ride("Meetup", club, title, start_dt, url, start, desc,
                                   venue.get("name"), address, route_cache))
    return rides


# ---- WordPress "The Events Calendar" sites (Bicycle Colorado, ...) ---------------------
_geocode_cache = {}


def geocode(query):
    """Address -> [lat, lng] via OpenStreetMap Nominatim (1 request/second, cached). None if not found."""
    key = re.sub(r"\s+", " ", query.strip().lower())
    if key in _geocode_cache:
        return _geocode_cache[key]
    hit = None
    try:
        time.sleep(1.0)
        res = http_get("https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
            {"format": "jsonv2", "limit": 1, "countrycodes": "us", "q": query}))
        # only accept a specific place or address, never a whole town or county
        if res and res[0].get("addresstype") not in ("city", "town", "village", "county", "state", "municipality"):
            hit = [float(res[0]["lat"]), float(res[0]["lon"])]
    except Exception as exc:
        raise RuntimeError("geocoder unavailable") from exc
    _geocode_cache[key] = hit
    return hit


def fetch_tribe_calendar(club, cfg, first, last, route_cache):
    rides, page = [], 1
    cats = [c.lower() for c in club.get("categories", [])]
    while page <= 5:
        q = urllib.parse.urlencode({"per_page": 50, "page": page, "start_date": first.isoformat(),
                                    "end_date": (last + dt.timedelta(days=1)).isoformat()})
        data = http_get(f"{club['id'].rstrip('/')}/wp-json/tribe/events/v1/events?{q}")
        events = records(data, "events", on_cancel=lambda ev: withdraw(club, ev.get("url")))
        for ev in events:
            names = [c.get("name", "").lower() for c in ev.get("categories") or []]
            if cats and not any(c in names for c in cats):
                continue
            if ev.get("all_day"):
                continue
            title = html.unescape(ev.get("title") or "").strip()
            desc = ev.get("description") or ""
            start_dt = dt.datetime.strptime(ev["start_date"], "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=ZoneInfo(ev.get("timezone") or "America/Denver")).astimezone(TZ)
            if not (first <= start_dt.date() <= last) or not looks_like_ride(title, clean_text(desc)):
                continue
            if not title_ok(club, title):
                continue
            venue = ev.get("venue") if isinstance(ev.get("venue"), dict) else {}
            place = html.unescape(venue.get("venue") or "")
            address = ", ".join(x for x in (venue.get("address"), venue.get("city"),
                                            venue.get("stateprovince") or venue.get("state")) if x)
            start = None
            if venue.get("geo_lat") and venue.get("geo_lng"):
                start = [float(venue["geo_lat"]), float(venue["geo_lng"])]
            elif venue.get("address") and venue.get("city"):
                start = geocode(f"{address}, Colorado")
            if not start and place and venue.get("city"):
                start = geocode(f"{place}, {venue['city']}, Colorado")
            if not start:
                log(f"    {title} ({start_dt:%a %m/%d}): meeting point could not be located - skipped")
                continue
            if not in_range(club, start, cfg):
                continue
            organizer = (ev.get("organizer") or [{}])[0].get("organizer")
            host = dict(club, name=html.unescape(organizer) if organizer else club["name"])
            rides.append(calendar_ride(club.get("label", "Event calendar"), host, title, start_dt,
                                       ev.get("url") or club.get("url"), start, desc, place, address, route_cache))
        if page >= (data.get("total_pages") or 1):
            break
        page += 1
    return rides


# ---- Any public iCal feed that carries GEO coordinates or a street address --------------
def fetch_ical_feed(club, cfg, first, last, route_cache):
    rides = []
    text = http_get(club["id"], headers={"Accept": "text/calendar"}, raw=True).decode("utf-8", "replace")
    for ev in calendar_events(text, club):
        title = (ev.get("SUMMARY") or "").strip()
        desc = ev.get("DESCRIPTION") or ""
        if not title:
            continue
        if not looks_like_ride(title, desc) or not title_ok(club, title):
            continue
        starts = ical_occurrences(ev, first, last)
        if not starts:
            continue
        start = None
        if ev.get("GEO") and ";" in ev["GEO"]:
            try:
                start = [float(x) for x in ev["GEO"].split(";")[:2]]
            except ValueError:
                start = None
        loc = (ev.get("LOCATION") or "").strip()
        if not start and re.search(r"\d", loc):   # looks like a street address
            start = geocode(loc if re.search(r"\bCO\b|Colorado", loc) else f"{loc}, Colorado")
        if not start:
            log(f"    {title}: meeting point could not be located - skipped")
            continue
        if not in_range(club, start, cfg):
            continue
        for start_dt in starts:
            url = ev.get("URL")
            if not url or url == club["id"]:
                url = club.get("url") or ""
            ride = calendar_ride(club.get("label", "Club calendar"), club, title, start_dt, url,
                                 start, desc, None, loc, route_cache)
            # The public club URL may be shared by many calendar entries. Never publish a feed URL or raw UID.
            occurrence = ev.get("_ORIGINAL_DATE") or (start_dt.date().isoformat() if ev.get("RRULE") else "")
            ride["event_key"] = calendar_key(club, ev, occurrence)
            if occurrence:
                ride["series_key"] = calendar_key(club, ev, "")
            ride["id"] = ride["event_key"]
            rides.append(ride)
    return rides


# --------------------------------------------------------------------------------------
# Boulder feed (public data branch of github.com/RBergua/boulderrides, MIT)
# --------------------------------------------------------------------------------------
def fetch_boulder_feed(cfg, first, last, withdrawn=None):
    base = cfg.get("boulder_feed")
    if not base:
        return [], {}
    rides = http_get(base + "club_rides.json", timeout=90)
    keep = []
    club = {"_withdrawn": withdrawn} if withdrawn is not None else {}
    for r in records(rides, on_cancel=lambda ev: withdraw(club, ev.get("url"))):
        if r.get("unverified"):
            raise RuntimeError("upstream listing not verified")
        try:
            d = dt.date.fromisoformat(r["date"].split(" ")[0])
        except (KeyError, ValueError):
            raise ValueError("invalid Boulder ride date")
        if first <= d <= last:
            # Only copy the public ride schema from the external aggregator.
            r = {k: r[k] for k in ("id", "source", "club_id", "club_name", "title", "date", "starts_at",
                 "url", "starting_location", "women_only", "route_id", "dist_mi", "elev_gain_ft", "route",
                 "description", "pace_mph", "start_name", "start_address", "signup_url", "signup_label") if k in r}
            r["description"] = clean_text(r.get("description"))
            r["region"] = "boulder"
            r["_feed"] = True
            keep.append(r)
    detailed = {}
    try:
        for r in http_get(base + "detailed_weather.json").get("rides", []):
            if not isinstance(r, dict) or r.get("status") != "available" or private_record(r):
                continue
            key = (r.get("club_name"), r.get("ride_title"), r.get("date"))
            if all(isinstance(field, str) and field for field in key):
                # Legacy forecasts have no stable ID. Ambiguous matches stay unavailable.
                detailed[key] = r if key not in detailed else None
    except Exception:  # noqa: BLE001
        log("  Boulder detailed weather unavailable")
    return keep, detailed


# --------------------------------------------------------------------------------------
# Rides
# --------------------------------------------------------------------------------------
def private_record(record):
    """Honor upstream visibility before any venue, track or fallback lookup."""
    return (bool(record.get("private") or record.get("is_private") or record.get("hidden"))
            or any(str(record.get(key, "")).strip().lower() in {"private", "confidential", "hidden"}
                   for key in ("CLASS", "visibility", "privacy", "status")))


def records(payload, key=None, on_cancel=None):
    """A syntactically valid error response is not a successful empty event listing."""
    if key is not None:
        payload = payload.get(key) if isinstance(payload, dict) else None
    if not isinstance(payload, list):
        raise ValueError("invalid event listing")
    if on_cancel:
        # Read all explicit withdrawals even if a sibling row is malformed.
        active, invalid = [], False
        for item in payload:
            venue = item.get("venue") if isinstance(item, dict) else None
            if isinstance(item, dict) and (private_record(item) or cancelled(item)
                                           or isinstance(venue, dict) and private_record(venue)):
                try:
                    on_cancel(item)
                except (KeyError, TypeError, ValueError):
                    # A broken withdrawal must not prevent us reading the next one.
                    invalid = True
            else:
                active.append(item)
        if invalid:
            raise ValueError("invalid withdrawal")
        payload = active
    if not all(isinstance(item, dict) for item in payload):
        raise ValueError("invalid event listing")
    return payload


def event_url_key(url):
    return url.rstrip("/") if isinstance(url, str) else ""


def withdraw(club, identifier):
    """Remember explicit removals even if the next request for this club fails."""
    if event_url_key(identifier) and "_withdrawn" in club:
        club["_withdrawn"].add(event_url_key(identifier))


def calendar_key(club, ev, occurrence):
    fallback = (ev.get("URL") or club.get("url") or "") + ev.get("SUMMARY", "").strip()
    return ride_id(feed_key(club), ev.get("UID") or fallback, occurrence)


def calendar_events(text, club=None):
    invalid = ("BEGIN:VCALENDAR" not in text or "END:VCALENDAR" not in text
               or text.count("BEGIN:VEVENT") != text.count("END:VEVENT"))
    events = parse_ical(text)
    overrides = {}
    active = []
    for ev in events:
        # A RECURRENCE-ID replaces the original weekly occurrence, whether
        # canceled or rescheduled. Keep the original date as its identity.
        if ev.get("RECURRENCE-ID") and ev.get("UID"):
            original = ical_start({"DTSTART": ev["RECURRENCE-ID"], "_TZID": ev.get("_ORIGINAL_TZ")})
            if original:
                ev["_ORIGINAL_DATE"] = original.date().isoformat()
                overrides.setdefault(ev["UID"], []).append(original.strftime("%Y%m%d"))
            else:
                invalid = True
        if private_record(ev) or cancelled(ev):
            if club:
                if club["source"] == "ical":
                    withdraw(club, calendar_key(club, ev, ev.get("_ORIGINAL_DATE", "")))
                else:
                    withdraw(club, ev.get("URL"))
            continue
        active.append(ev)
    if invalid:  # collect withdrawals before reporting malformed siblings
        raise ValueError("invalid calendar")
    for ev in active:
        if not ical_start(ev) and not re.fullmatch(r"\d{8}", ev.get("DTSTART", "")):
            raise ValueError("calendar entry missing or invalid start")
        if ev.get("RRULE") and ev.get("UID") in overrides:
            ev["EXDATE"] = ",".join([ev.get("EXDATE", "")] + overrides[ev["UID"]])
    return active


def finite(value):
    """JSON numbers only. Python's bool is an int, but browsers reject it as a measurement."""
    return type(value) in (int, float) and math.isfinite(value)


def validate_ride(ride):
    """Validate before admitting one bad provider record to the shared geometry and sort stages."""
    start_dt = ride_start(ride)
    ride["starts_at"] = start_dt.isoformat()
    if not all(isinstance(ride.get(k), str) and ride[k] for k in ("title", "source", "club_name")):
        raise ValueError("invalid event metadata")
    for key in ("description", "id", "event_key", "series_key", "start_name", "start_address", "signup_label"):
        if ride.get(key) is not None and not isinstance(ride[key], str):
            raise ValueError("invalid event metadata")
    for key in ("route_id", "club_id"):
        if ride.get(key) is not None and type(ride[key]) not in (str, int):
            raise ValueError("invalid identifier")
    if ride.get("women_only") is not None and not isinstance(ride["women_only"], bool):
        raise ValueError("invalid eligibility")
    route = ride.get("route") or []
    if not isinstance(route, list):
        raise ValueError("invalid route")
    start = ride.get("starting_location") or (route[0] if route else [])
    if len(start) < 2 or not all(finite(v) for v in start[:2]):
        raise ValueError("invalid meeting point")
    ride["starting_location"] = start[:2]
    for point in route:
        if not isinstance(point, list) or len(point) < 2 or not all(finite(v) for v in point[:2]):
            raise ValueError("invalid route point")
        if len(point) < 4:
            point.extend([None] * (4 - len(point)))
        del point[4:]
        if point[2] is not None and not finite(point[2]):
            raise ValueError("invalid route elevation")
        if point[3] not in (0, 1, None) or isinstance(point[3], bool):
            point[3] = None
    for k in ("dist_mi", "elev_gain_ft", "pace_mph", "_speed_mph"):
        if ride.get(k) is not None and not finite(ride[k]):
            raise ValueError("invalid ride statistic")
    for k in ("url", "signup_url"):
        if ride.get(k) is not None and not public_url(ride[k]):
            ride[k] = None
    return start_dt


def cancelled(event):
    return (event.get("cancelled") is True or event.get("canceled") is True
            or str(event.get("status") or event.get("STATUS")).strip().lower() in {"cancelled", "canceled"}
            or re.search(r"\bcancell?ed\b", str(event.get("title") or event.get("name") or event.get("SUMMARY")), re.I))


def feed_key(club):
    # An opaque ID distinguishes clubs using the same provider, including calendars with private feed URLs.
    raw = f"{club['source']}|{club.get('rwgps_kind', '')}|{club['id']}"
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


def retain_upcoming(previous, now, last):
    """Never extend the age of a cached listing. UTC timestamps handle both Denver clock changes."""
    for ride in previous:
        try:
            start = validate_ride(ride)
            if (start.date() <= last and not private_record(ride) and not cancelled(ride)
                    and publishable(ride, now.timestamp())):
                yield dict(ride, unverified=True)
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError, IndexError):
            continue  # no dated provenance, no fallback


def reconcile_ids(fresh, previous):
    """Preserve deep links and calendar UIDs when a uniquely identifiable event moves."""
    def index(rides):
        by_event = {}
        for r in rides:
            key = r.get("event_key") or event_url_key(r.get("url"))
            if key:
                by_event.setdefault(key, []).append(r)
        return by_event

    before = index(previous)
    for event, group in index(fresh).items():
        old = before.get(event, [])
        if len(group) == len(old) == 1:
            # A weekly series may expose just one occurrence at a time. Don't merge successive weeks.
            if group[0]["source"] != "Strava" or old[0]["date"][:10] == group[0]["date"][:10]:
                group[0]["id"] = old[0]["id"]
        else:
            for ride in group:
                def same_option(r):
                    # Ride with GPS assigns each event a URL and each alternative
                    # a route ID. Moving the whole event needn't invalidate every link.
                    return (str(r.get("route_id")) == str(ride.get("route_id"))
                            and (ride["source"] == "Ride with GPS" or r["date"][:10] == ride["date"][:10]))

                candidates = [r for r in old if same_option(r)]
                if len(candidates) == 1 and sum(same_option(r) for r in group) == 1:
                    ride["id"] = candidates[0]["id"]

    # A second provider can take over when a listing goes dark. Only transfer
    # its original ID if the match is unique in both snapshots.
    claimed = {r["id"] for r in fresh}
    prior_ids = {r["id"] for r in previous}
    for ride in fresh:
        if ride["id"] in prior_ids:
            continue
        candidates = [r for r in previous if r["id"] not in claimed and same_listing(r, ride)]
        if len(candidates) == 1 and sum(same_listing(candidates[0], r) for r in fresh) == 1:
            ride["id"] = candidates[0]["id"]
            claimed.add(ride["id"])


def publishable(ride, cutoff):
    return (ride_start(ride).timestamp() > cutoff
            and 0 <= cutoff - parse_iso(ride["verified_at"]).timestamp() < 86400)


def update_counts(reports, rides):
    for report in reports:
        report["count"] = sum(r["feed_key"] == report["key"] for r in rides)
        if report["state"] == "failed":
            report["retained"] = report["count"]


def build_rides(cfg, previous=None, *, prior_rides=(), prior_status=None):
    first, last = date_window(cfg["days_ahead"])
    now = now_local().replace(microsecond=0)
    log(f"Rides window: {first} .. {last}")
    rides, failures, reports = [], [], []
    rw_cache, st_cache, boulder_detailed = {}, {}, {}
    prior_checks = {s["key"]: s for s in (prior_status or {}).get("sources", [])
                    if isinstance(s, dict) and isinstance(s.get("key"), str)}
    history = []
    for r in prior_rides:
        try:
            if isinstance(r, dict) and r.get("id"):
                validate_ride(r)
                history.append(r)
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError, IndexError):
            continue
    withdrawn = set()

    try:
        token = strava_token()
    except Exception:
        token = None
    auth = {"Authorization": f"Bearer {token}"} if token else None

    clubs = list(cfg["clubs"])
    if cfg.get("boulder_feed"):
        clubs.append({"name": "Boulder feed", "source": "feed", "id": cfg["boulder_feed"]})
    for club in clubs:
        provider = club["source"]
        club = dict(club, _withdrawn=withdrawn)
        key = feed_key(club)
        earlier = [r for r in history if r.get("feed_key") == key]
        stamp = now_local().replace(microsecond=0).isoformat()
        report = {"key": key, "provider": provider, "club": club["name"], "checked_at": stamp,
                  "last_success": prior_checks.get(key, {}).get("last_success"), "retained": 0}
        if club.get("enabled") is False or (provider == "strava" and not auth and not os.environ.get("STRAVA_REFRESH_TOKEN")):
            reports.append(dict(report, state="disabled", count=0))
            continue
        try:
            if provider == "rwgps":
                got = fetch_rwgps_club(club, cfg, first, last, rw_cache)
            elif provider == "strava":
                if not auth:
                    raise RuntimeError("Strava authorization unavailable")
                got = fetch_strava_club(club, cfg, first, last, auth, st_cache, previous)
            elif provider == "meetup":
                got = fetch_meetup_group(club, cfg, first, last, rw_cache)
            elif provider == "tribe":
                got = fetch_tribe_calendar(club, cfg, first, last, rw_cache)
            elif provider == "ical":
                got = fetch_ical_feed(club, cfg, first, last, rw_cache)
            elif provider == "feed":
                got, boulder_detailed = fetch_boulder_feed(cfg, first, last, withdrawn)
            else:
                raise ValueError("unknown provider")
            candidates = records(got, on_cancel=lambda r: withdraw(club, r.get("event_key") or r.get("url")))
            got = []
            for r in candidates:
                start = validate_ride(r)
                if start.timestamp() <= now.timestamp() or start.date() > last:
                    continue
                r.update(feed_key=key, verified_at=stamp, unverified=False)
                got.append(r)
            report.update(state="ok" if got else "empty", last_success=stamp, found=len(got))
        except Exception as exc:
            # Never include a response body, URL or provider error string in the public status.
            if isinstance(getattr(exc, "reason", exc), TimeoutError):
                reason = "timeout"
            elif isinstance(exc, (ValueError, KeyError, TypeError, IndexError, AttributeError)):
                reason = "malformed"
            else:
                reason = "unavailable"
            failures.append(f"{club['name']} ({provider}): {reason}")
            got = list(retain_upcoming(earlier, now, last))
            if provider == "feed":
                for r in got:
                    r["_feed"] = True
            report.update(state="failed", reason=reason)
            if report["last_success"] is None and got:
                report["last_success"] = got[0]["verified_at"]
        reports.append(report)
        log(f"  {club['name']} [{provider}]: {report['state']}, {len(got)} ride(s)")
        rides.extend(got)

    for cache in (rw_cache, st_cache):
        for route in cache.values():
            if route and route["needs_osm"]:
                try:
                    tags = osm_surfaces([p[:2] for p in route["points"]])
                except Exception:
                    tags = None
                    log("    OpenStreetMap surfaces unavailable")
                if tags:
                    for p, tag in zip(route["points"], tags):
                        p[3] = tag
                route["needs_osm"] = False

    # Check time again after the slow network lookups.
    upcoming = []
    cutoff = now_local().timestamp()
    for r in rides:
        event = r.get("event_key") or event_url_key(r.get("url"))
        if event in withdrawn or r.get("series_key") in withdrawn:
            continue
        if not publishable(r, cutoff):
            continue
        # A previously attached route is not a confirmed route during a club
        # outage. Keep the event and meetup, but never export stale geometry.
        r["route"] = [] if r.get("unverified") else thin_route(r.get("route") or [])
        upcoming.append(r)
    rides, warnings = finish_rides(upcoming, cfg)
    reconcile_ids(rides, history)
    update_counts(reports, rides)
    rides.sort(key=lambda r: (ride_start(r).timestamp(), r["club_name"], r["title"]))
    return rides, boulder_detailed, failures, warnings, reports


def _norm_title(t):
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def same_listing(a, b):
    """Use actual proximity, not a rounded grid cell. Keep separate route options."""
    if a["date"] != b["date"] or ride_start(a).timestamp() != ride_start(b).timestamp():
        return False
    if a.get("route_id") and b.get("route_id") and str(a["route_id"]) != str(b["route_id"]):
        return False
    if a.get("event_key") and b.get("event_key") and a.get("feed_key") == b.get("feed_key"):
        return a["event_key"] == b["event_key"]
    if not (a.get("event_key") or b.get("event_key")) and a.get("url") and (
            event_url_key(a["url"]) == event_url_key(b.get("url"))):
        return True
    if a.get("source") == b.get("source") and a.get("url") != b.get("url"):
        return False
    return (_norm_title(a["title"]) == _norm_title(b["title"])
            and haversine_m(*a["starting_location"][:2], *b["starting_location"][:2]) < 300)


def finish_rides(rides, cfg):
    """
    Final pass over every ride, whatever its source:
      - assigns the area from the start point, drops rides outside coverage
      - re-measures distance and unpaved share from the route geometry and uses the
        measured distance when the source's own figure is missing or off by more than 10 %
      - validates dates, coordinates and elevation figures
      - removes duplicates (the same ride published on two platforms)
    """
    out, warnings = [], []
    for r in rides:
        label = f"{r.get('club_name')} / {r.get('title')} ({r.get('date')})"
        try:
            dt.datetime.strptime(r["date"], "%Y-%m-%d %H:%M")
            start = r.get("starting_location") or (r["route"][0][:2] if r.get("route") else None)
            lat, lng = float(start[0]), float(start[1])
        except (KeyError, TypeError, ValueError, IndexError):
            warnings.append(f"dropped (bad date or start point): {label}")
            continue
        region = region_for([lat, lng], cfg)
        if not region:
            warnings.append(f"dropped (starts outside coverage): {label}")
            continue
        r["region"] = region
        r["starting_location"] = [round(lat, 5), round(lng, 5)]
        if not r.get("id"):
            r["id"] = ride_id(r.get("url") or r["club_name"] + r["title"], r.get("route_id"), r["date"])
        for key in ("description", "start_name", "start_address", "signup_url", "signup_label"):
            r.setdefault(key, None)
        r["route"] = [p for p in (r.get("route") or [])
                      if len(p) >= 2 and -90 <= p[0] <= 90 and -180 <= p[1] <= 180]
        measured_m, unpaved_pct = route_metrics(r["route"])
        r["has_route"] = measured_m is not None
        r["unpaved_pct"] = unpaved_pct
        if measured_m is not None:
            measured_mi = round(measured_m * MI_PER_M, 1)
            stated = r.get("dist_mi")
            if stated is None or stated <= 0:
                r["dist_mi"] = measured_mi
            elif abs(measured_mi - stated) > max(0.5, 0.10 * stated):
                warnings.append(f"distance corrected {stated} -> {measured_mi} mi (measured from route): {label}")
                r["dist_mi"] = measured_mi
            # start pin more than 2 miles from the route: trust the route
            off = miles_between(r["starting_location"], r["route"][0][:2])
            if off > 2 and miles_between(r["starting_location"], r["route"][-1][:2]) > 2:
                warnings.append(f"start pin was {off:.1f} mi from its route, moved to route start: {label}")
                r["starting_location"] = [round(r["route"][0][0], 5), round(r["route"][0][1], 5)]
        else:
            r["dist_mi"] = r["elev_gain_ft"] = None
        gain = r.get("elev_gain_ft")
        if gain is not None and (gain < 0 or (r.get("dist_mi") and gain / r["dist_mi"] > 600)):
            warnings.append(f"elevation gain {gain} ft looks wrong and was removed: {label}")
            r["elev_gain_ft"] = None
        r["ride_type"] = ride_type_for(r["title"], r.get("description") or "", unpaved_pct)
        r["pace_mph"] = r.get("_speed_mph", r.get("pace_mph"))
        out.append(r)

    best = []
    direct = {event_url_key(r["url"]) for r in out if r.get("url") and not (
        r.get("unverified") or r.get("_feed") or r.get("event_key") or r["source"] == "Strava")}
    for r in sorted(out, key=lambda r: (bool(r.get("unverified")), not r["has_route"], bool(r.get("_feed")))):
        # An outdated route or time must not compete with the new listing.
        superseded = (r.get("unverified") and not r.get("event_key") and r.get("url")
                      and any(not p.get("unverified") and event_url_key(p.get("url")) == event_url_key(r["url"])
                              and (r["source"] != "Strava" or p["date"][:10] == r["date"][:10]) for p in best))
        if (superseded or (r.get("_feed") and event_url_key(r.get("url")) in direct)
                or any(same_listing(p, r) for p in best)):
            warnings.append(f"duplicate removed: {r['id']}")
        else:
            best.append(r)
    return best, warnings


def previous_strava_routes(path):
    """Strava routes from the last published club_rides.json, keyed by route id (see strava_route)."""
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for r in json.load(f):
                if (r.get("source") == "Strava" and r.get("route_id") and r.get("route")
                        and not r.get("_feed") and not r.get("unverified")):
                    out[str(r["route_id"])] = {
                        "name": "", "points": r["route"], "needs_osm": any(p[3] is None for p in r["route"]),
                        "distance": r["dist_mi"] / MI_PER_M if r.get("dist_mi") else None,
                        "gain": r["elev_gain_ft"] / FT_PER_M if r.get("elev_gain_ft") is not None else None,
                    }
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        pass
    return out


def club_directory(cfg, rides):
    """The club badge list shown on the "More" page (data/clubs.json)."""
    strava_on = bool(os.environ.get("STRAVA_REFRESH_TOKEN"))
    out = []
    for c in cfg["clubs"]:
        if c.get("enabled") is False:
            continue
        url = c.get("url")
        if not url:
            if c["source"] == "strava":
                url = f"https://www.strava.com/clubs/{c['id']}"
            elif c["source"] == "meetup":
                url = f"https://www.meetup.com/{c['id']}/"
            elif c["source"] == "tribe":
                url = c["id"]
            elif c["source"] == "ical":
                continue  # do not expose a subscription URL without an explicit public club URL
            else:
                kind = "clubs" if c.get("rwgps_kind") == "club" else "organizations"
                url = f"{RWGPS}/{kind}/{c['id']}"
        out.append({"name": c["name"], "url": url, "region": c.get("region", "denver"), "source": c["source"],
                    "active": c["source"] != "strava" or strava_on})
    listed = {c["name"].lower() for c in out}
    for r in rides:  # Boulder clubs that have a ride in the current feed
        if r.get("_feed") and r["club_name"].lower() not in listed:
            listed.add(r["club_name"].lower())
            if r.get("source") == "Strava" and r.get("club_id"):
                url = f"https://www.strava.com/clubs/{r['club_id']}"
            elif r.get("source") == "Ride with GPS" and r.get("club_id"):
                url = f"{RWGPS}/organizations/{r['club_id']}"
            else:
                url = "https://boulderrides.cc"
            out.append({"name": r["club_name"], "url": url, "region": "boulder", "source": "feed", "active": True})
    if cfg.get("boulder_feed"):
        out.append({"name": "All Boulder clubs: boulderrides.cc", "url": "https://boulderrides.cc",
                    "region": "boulder", "source": "feed", "active": True})
    return out


# --------------------------------------------------------------------------------------
# Races & events (BikeReg + hand-maintained extras)
# --------------------------------------------------------------------------------------
BIKEREG_DATE = re.compile(r"/Date\((-?\d+)([+-]\d{4})?\)/")


def bikereg_date(s):
    m = BIKEREG_DATE.match(s or "")
    if not m:
        return None
    off = m.group(2) or "+0000"
    tz = dt.timezone(dt.timedelta(hours=int(off[:3]), minutes=int(off[0] + off[3:])))
    return dt.datetime.fromtimestamp(int(m.group(1)) / 1000, tz).date()


def build_races(cfg):
    today = now_local().date()
    horizon = today + dt.timedelta(days=cfg["races_days_ahead"])
    out, page, fetched = [], 0, 0
    while True:
        data = http_get(f"https://www.bikereg.com/api/search?states=CO&startpage={page}")
        events = data.get("MatchingEvents") or []
        for e in events:
            name = (e.get("EventName") or "").strip()
            start = bikereg_date(e.get("EventDate"))
            end = bikereg_date(e.get("EventEndDate")) or start
            lat, lng = e.get("Latitude"), e.get("Longitude")
            if not name or not start or lat is None or lng is None:
                continue
            if name.lower().startswith("volunteer"):
                continue
            if end < today or start > horizon or not region_for([lat, lng], cfg):
                continue
            days = [(start + dt.timedelta(days=i)).isoformat() for i in range(min((end - start).days, 13) + 1)]
            types = list(dict.fromkeys(e.get("EventTypes") or []))
            out.append({
                "name": name,
                "url": e.get("EventWebsite") or e.get("EventUrl") or "",
                "reg_link": e.get("EventUrl") or (f"https://www.bikereg.com/{e['EventId']}" if e.get("EventId") else ""),
                "location": e.get("EventCity") or "",
                "latitude": lat,
                "longitude": lng,
                "region": region_for([lat, lng], cfg),
                "type": types,
                "date": days[0] if len(days) == 1 else days,
            })
        page += 1
        fetched += len(events)
        if not events or fetched >= (data.get("ResultCount") or 0) or page > 30:
            break

    # Major events that are not on BikeReg: maintained by hand in backend/extra_events.json
    extra_path = os.path.join(HERE, "extra_events.json")
    if os.path.exists(extra_path):
        with open(extra_path, encoding="utf-8") as f:
            for e in json.load(f):
                dates = e["date"] if isinstance(e["date"], list) else [e["date"]]
                if dt.date.fromisoformat(dates[-1]) >= today and dt.date.fromisoformat(dates[0]) <= horizon:
                    out.append({k: v for k, v in e.items() if not k.startswith("_")})

    seen, uniq = set(), []
    for r in sorted(out, key=lambda r: (r["date"][0] if isinstance(r["date"], list) else r["date"], r["name"])):
        k = (r["name"].lower(), json.dumps(r["date"]))
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    log(f"Races: {len(uniq)} in the coverage area over the next {cfg['races_days_ahead']} days")
    return uniq


# --------------------------------------------------------------------------------------
# Weather (National Weather Service)
# --------------------------------------------------------------------------------------
NWS = "https://api.weather.gov"
NWS_HEADERS = {"Accept": "application/geo+json"}


def weather_symbol(text, daytime=True):
    t = (text or "").lower()
    if "thunder" in t:
        return "🌩️"
    if any(w in t for w in ("snow", "flurr", "blizzard", "sleet", "wintry", "ice", "freezing")):
        return "🌨️"
    if any(w in t for w in ("rain", "shower", "drizzle")):
        return "🌧️"
    if any(w in t for w in ("fog", "haze", "smoke", "mist")):
        return "🌫️"
    if "mostly sunny" in t or "mostly clear" in t:
        return "🌤️" if daytime else "🌙"
    if "partly" in t:
        return "⛅"
    if "mostly cloudy" in t:
        return "🌥️"
    if "cloud" in t or "overcast" in t:
        return "☁️"
    if "wind" in t or "breezy" in t or "blustery" in t:
        return "💨"
    if "sunny" in t or "clear" in t or "fair" in t:
        return "☀️" if daytime else "🌙"
    return "🌡️"


_points_cache = {}


def nws_point(lat, lng):
    key = (round(lat, 2), round(lng, 2))
    if key not in _points_cache:
        p = http_get(f"{NWS}/points/{key[0]},{key[1]}", headers=NWS_HEADERS)["properties"]
        _points_cache[key] = {"hourly": p["forecastHourly"], "grid": p["forecastGridData"]}
    return _points_cache[key]


def hour_label(h):
    return f"{h % 12 or 12} {'AM' if h < 12 else 'PM'}"


def build_weather(cfg):
    lat, lng = cfg["weather_point"]
    periods = http_get(nws_point(lat, lng)["hourly"], headers=NWS_HEADERS)["properties"]["periods"]
    out = {}
    for p in periods:
        start = parse_iso(p["startTime"]).astimezone(TZ)
        dst = bool(start.dst())
        wanted = (9, 16) if dst else (10, 14)  # same display hours as the Boulder site
        if start.hour not in wanted:
            continue
        temp = p["temperature"]
        if p.get("temperatureUnit") == "C":
            temp = round(temp * 9 / 5 + 32)
        out.setdefault(start.date().isoformat(), []).append({
            "time": hour_label(start.hour),
            "temperature_F": temp,
            "description": p.get("shortForecast") or "",
            "symbol": weather_symbol(p.get("shortForecast"), p.get("isDaytime", True)),
        })
    log(f"Weather: {len(out)} day(s) for {lat},{lng}")
    return out


# ---- detailed (along-the-route) weather ----------------------------------------------
DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?")
COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def _series(layer):
    """NWS gridpoint layer -> [(start, end, value), ...]"""
    out = []
    for v in (layer or {}).get("values", []):
        start_s, dur_s = v["validTime"].split("/")
        start = parse_iso(start_s)
        d, h, m = (int(x or 0) for x in DURATION.match(dur_s).groups())
        out.append((start, start + dt.timedelta(days=d, hours=h, minutes=m), v["value"]))
    return out


def _at(series, when):
    for start, end, value in series:
        if start <= when < end:
            return value
    return None


_grid_cache = {}


def grid_forecast(lat, lng):
    pt = nws_point(lat, lng)
    if pt["grid"] not in _grid_cache:
        g = http_get(pt["grid"], headers=NWS_HEADERS)["properties"]
        hourly = http_get(pt["hourly"], headers=NWS_HEADERS)["properties"]["periods"]
        _grid_cache[pt["grid"]] = {
            "temp": _series(g.get("temperature")), "feels": _series(g.get("apparentTemperature")),
            "wind": _series(g.get("windSpeed")), "gust": _series(g.get("windGust")),
            "dir": _series(g.get("windDirection")), "pop": _series(g.get("probabilityOfPrecipitation")),
            "text": [(parse_iso(p["startTime"]), parse_iso(p["endTime"]), (p.get("shortForecast"), p.get("isDaytime", True))) for p in hourly],
        }
    return _grid_cache[pt["grid"]]


def c_to_f(c):
    return None if c is None else round(c * 9 / 5 + 32)


def kmh_to_mph(k):
    return None if k is None else round(k * 0.621371, 1)


def sun_times(day, lat, lng):
    """Sunrise / sunset (NOAA solar calculator), as local datetimes. None in polar day/night."""
    n = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1 + 0.5)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                       - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    cos_ha = (math.cos(math.radians(90.833)) / (math.cos(math.radians(lat)) * math.cos(decl))
              - math.tan(math.radians(lat)) * math.tan(decl))
    if abs(cos_ha) > 1:
        return None, None
    ha = math.degrees(math.acos(cos_ha))
    base = dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc)
    rise = base + dt.timedelta(minutes=720 - 4 * (lng + ha) - eqtime)
    sset = base + dt.timedelta(minutes=720 - 4 * (lng - ha) - eqtime)
    return rise.astimezone(TZ), sset.astimezone(TZ)


def point_at(route, cum, dist_m):
    """[lat, lng] at dist_m along the route."""
    if dist_m <= 0:
        return route[0][:2]
    if dist_m >= cum[-1]:
        return route[-1][:2]
    lo, hi = 0, len(cum) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if cum[mid] <= dist_m:
            lo = mid
        else:
            hi = mid
    span = (cum[hi] - cum[lo]) or 1.0
    t = (dist_m - cum[lo]) / span
    return [route[lo][0] + (route[hi][0] - route[lo][0]) * t, route[lo][1] + (route[hi][1] - route[lo][1]) * t]


def boulder_forecast(ride, forecast):
    """Project public sample fields only, then check the forecast against this ride's track."""
    speed = forecast.get("average_speed_mph")
    dist = forecast.get("dist_miles")
    if not (finite(speed) and speed > 0 and finite(dist) and dist > 0):
        raise ValueError("invalid forecast statistics")
    if forecast.get("route_id") is not None and str(forecast["route_id"]) != str(ride.get("route_id")):
        raise ValueError("different route")
    route = ride["route"]
    cum = cumulative_m(route)
    if abs(dist - cum[-1] * MI_PER_M) > max(0.5, 0.1 * dist):
        raise ValueError("different distance")
    fields = ("dist_miles", "lat", "lon", "temp_F", "feels_like_F", "wind_speed_mph",
              "wind_gust_mph", "rain_chance")
    samples = []
    for sample in forecast["samples"]:
        if private_record(sample) or not all(finite(sample[k]) for k in fields):
            raise ValueError("invalid forecast sample")
        when = parse_iso(sample["timestamp"]).astimezone(TZ)
        mi = sample["dist_miles"]
        if not samples:
            if mi != 0 or abs(when.timestamp() - ride_start(ride).timestamp()) >= 60:
                raise ValueError("different start")
        elif mi <= samples[-1]["dist_miles"] or when.timestamp() <= previous_time:
            raise ValueError("out-of-order forecast")
        previous_time = when.timestamp()
        # Boulder samples have rounded mileages and can be offset along a thinned track.
        lat, lon = point_at(route, cum, mi / MI_PER_M)
        if (not -90 <= sample["lat"] <= 90 or not -180 <= sample["lon"] <= 180
                or haversine_m(lat, lon, sample["lat"], sample["lon"]) > 1000):
            raise ValueError("off-route forecast")
        if sample["wind_dir"] not in (*COMPASS, "") or not isinstance(sample["symbol"], str):
            raise ValueError("invalid weather fields")
        clean = {k: sample[k] for k in fields}
        clean.update(timestamp=when.isoformat(), wind_dir=sample["wind_dir"],
                     symbol=clean_text(sample["symbol"], 8), description=clean_text(sample.get("description"), 120))
        samples.append(clean)
    if len(samples) < 2 or abs(samples[-1]["dist_miles"] - dist) > max(0.5, 0.1 * dist):
        raise ValueError("incomplete forecast")
    result = {"status": "available", "average_speed_mph": speed, "samples": samples}
    for key in ("sunrise", "sunset"):
        if forecast.get(key):
            result[key] = parse_iso(forecast[key]).astimezone(TZ).isoformat()
    return result


def build_detailed_weather(rides, boulder_detailed, interval_min=20):
    out = []
    matches = Counter((r["club_name"], r["title"], r["date"]) for r in rides if r.get("_feed"))
    for r in rides:
        base = {"ride_id": r["id"], "club_name": r["club_name"], "ride_title": r["title"], "date": r["date"],
                "dist_miles": r["dist_mi"], "average_speed_mph": r.get("_speed_mph"),
                "status": "not available", "samples": []}
        if r.get("unverified") or not r.get("dist_mi") or not r.get("route"):
            out.append(base)
            continue
        if r.get("_feed"):
            key = (r["club_name"], r["title"], r["date"])
            if matches[key] == 1 and boulder_detailed.get(key):
                try:
                    base.update(boulder_forecast(r, boulder_detailed[key]))
                except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
                    log("  Boulder forecast does not match this ride")
            out.append(base)
            continue
        speed = r.get("_speed_mph")
        if not speed or speed <= 0:
            out.append(base)
            continue
        try:
            start = ride_start(r)
            cum = cumulative_m(r["route"])
            total_mi = cum[-1] * MI_PER_M
            samples, k = [], 0
            while True:
                mi = min(speed * k * interval_min / 60, total_mi)
                when = start + dt.timedelta(minutes=k * interval_min if mi < total_mi else total_mi / speed * 60)
                lat, lng = point_at(r["route"], cum, mi / MI_PER_M)
                g = grid_forecast(lat, lng)
                temp = c_to_f(_at(g["temp"], when))
                if temp is None:
                    raise ValueError("forecast does not reach the ride time yet")
                wind = kmh_to_mph(_at(g["wind"], when)) or 0.0
                gust = kmh_to_mph(_at(g["gust"], when))
                deg = _at(g["dir"], when)
                text, daytime = _at(g["text"], when) or ("", True)
                samples.append({
                    "timestamp": when.replace(microsecond=0).isoformat(),
                    "dist_miles": round(mi, 2),
                    "lat": round(lat, 5), "lon": round(lng, 5),
                    "temp_F": temp,
                    "feels_like_F": c_to_f(_at(g["feels"], when)) if _at(g["feels"], when) is not None else temp,
                    "wind_speed_mph": wind,
                    "wind_dir": COMPASS[int((deg % 360) / 22.5 + 0.5) % 16] if deg is not None else "",
                    "wind_gust_mph": gust if gust is not None else wind,
                    "rain_chance": int(_at(g["pop"], when) or 0),
                    "symbol": weather_symbol(text, daytime),
                    "description": text or "",
                })
                if mi >= total_mi or k > 60:
                    break
                k += 1
            rise, sset = sun_times(start.date(), r["route"][0][0], r["route"][0][1])
            base.update({"status": "available", "samples": samples})
            if rise and sset:
                base.update({"sunrise": rise.replace(microsecond=0).isoformat(),
                             "sunset": sset.replace(microsecond=0).isoformat()})
        except Exception:  # noqa: BLE001
            log("  Detailed weather unavailable for a ride")
        out.append(base)
    log(f"Detailed weather: {sum(1 for r in out if r['status'] == 'available')} of {len(out)} ride(s)")
    return {"sample_interval_minutes": interval_min, "ride_count": len(out), "rides": out}


# --------------------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------------------
def write_json(path, data):
    """Writes only when the content changed. Returns True when written."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(ROOT, "data"))
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--only", default="rides,races,weather,detailed",
                    help="comma list of: rides, races, weather, detailed")
    args = ap.parse_args()
    want = set(args.only.split(","))
    with open(args.config, encoding="utf-8") as f:
        cfg = json.load(f)
    os.makedirs(args.out, exist_ok=True)
    problems = []

    # Geocoder results are kept between runs so each address is only ever looked up once
    geocache_path = os.path.join(args.out, "geocache.json")
    if os.path.exists(geocache_path):
        try:
            with open(geocache_path, encoding="utf-8") as f:
                _geocode_cache.update({k: v for k, v in json.load(f).items() if v})
        except (OSError, ValueError):
            pass

    def prior(name, default):
        try:
            with open(os.path.join(args.out, name + ".json"), encoding="utf-8") as f:
                result = json.load(f)
            return result if isinstance(result, type(default)) else default
        except (OSError, ValueError):
            return default

    last_status = prior("status", {})
    if not isinstance(last_status.get("sources"), list):
        last_status["sources"] = []
    if "rides" in want:
        rides, boulder_detailed, failures, warnings, reports = build_rides(
            cfg, previous_strava_routes(os.path.join(args.out, "club_rides.json")),
            prior_rides=prior("club_rides", []), prior_status=last_status)
        problems += failures
        detailed = None
        last_status["forecast_checked_at"] = None
        if "detailed" in want:
            try:
                detailed = build_detailed_weather(rides, boulder_detailed)
            except Exception:  # noqa: BLE001
                problems.append("Detailed weather unavailable")
            else:
                last_status["forecast_checked_at"] = now_local().replace(microsecond=0).isoformat()

    for name, fn in (("races", build_races), ("weather", build_weather)):
        if name in want:
            path = os.path.join(args.out, f"{name}.json")
            try:
                data = fn(cfg)
                if name == "weather" and not data:
                    raise ValueError("empty weather forecast")
                if name == "weather" and os.path.exists(path):
                    # The hourly forecast starts "now": keep today's earlier slots from the last run
                    today = now_local().date().isoformat()
                    with open(path, encoding="utf-8") as f:
                        old = json.load(f).get(today) or []
                    have = {e["time"] for e in data.get(today, [])}
                    merged = [e for e in old if e["time"] not in have] + data.get(today, [])
                    if merged:
                        data = {today: merged, **{k: v for k, v in data.items() if k != today}}
                write_json(path, data)
                if name == "weather":
                    last_status["weather_checked_at"] = now_local().replace(microsecond=0).isoformat()
            except Exception:  # noqa: BLE001 - keep the previous file on failure
                problems.append(f"{name} unavailable")

    status = {
        "generated_at": now_local().replace(microsecond=0).isoformat(),
        "strava_enabled": bool(os.environ.get("STRAVA_REFRESH_TOKEN")),
        "problems": problems,
        "forecast_checked_at": last_status.get("forecast_checked_at"),
        "weather_checked_at": last_status.get("weather_checked_at"),
        "sources": reports if "rides" in want else last_status.get("sources", []),
    }
    if "rides" in want:
        # Weather and race lookups can take minutes. Recheck both the event
        # clock and the verification deadline immediately before publication.
        cutoff = now_local().timestamp()
        keep = [i for i, ride in enumerate(rides) if publishable(ride, cutoff)]
        rides = [rides[i] for i in keep]
        update_counts(reports, rides)
        if detailed is not None:
            detailed.update(ride_count=len(keep), rides=[detailed["rides"][i] for i in keep])
        else:
            # Old forecasts contain meeting points and route samples for withdrawn rides.
            detailed = {"sample_interval_minutes": 20, "ride_count": 0, "rides": []}
        write_json(os.path.join(args.out, "detailed_weather.json"), detailed)
        public = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rides]
        ride_path = os.path.join(args.out, "club_rides.json")
        write_json(ride_path, public)
        with open(ride_path, "rb") as f:
            rides_sha256 = hashlib.sha256(f.read()).hexdigest()
        write_json(os.path.join(args.out, "clubs.json"), club_directory(cfg, rides))
        by_region = {}
        for r in public:
            by_region[r["region"]] = by_region.get(r["region"], 0) + 1
        log(f"Rides written: {len(public)} {by_region}")
        status.update({
            "rides_sha256": rides_sha256,
            "rides_total": len(public),
            "rides_unverified": sum(1 for r in public if r["unverified"]),
            "rides_by_region": by_region,
            "rides_by_source": {k: sum(1 for r in public if r["source"] == k) for k in sorted({r["source"] for r in public})},
            "rides_without_route": sum(1 for r in public if not r["has_route"]),
            "checks": [clean_text(w) for w in warnings],
        })
    else:
        # A weather-only refresh must not change the identity or health of the ride snapshot.
        status.update({k: v for k, v in last_status.items() if k.startswith("rides_") or k == "checks"})
        if "rides_sha256" in status and last_status.get("generated_at"):
            status["generated_at"] = last_status["generated_at"]
    write_json(os.path.join(args.out, "status.json"), status)
    if _geocode_cache:
        write_json(geocache_path, {k: v for k, v in sorted(_geocode_cache.items()) if v})
    if problems:
        log("Problems:\n  " + "\n  ".join(problems))
    return 0


if __name__ == "__main__":
    sys.exit(main())
