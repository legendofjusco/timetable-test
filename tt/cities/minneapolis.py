"""Minneapolis: METRO light rail (the Blue and Green lines), run by Metro Transit. Live train positions, trip updates and
alerts from Metro Transit's GTFS-realtime feeds, timetable from Metro Transit's GTFS. No key needed.

Metro Transit's feeds cover its buses too. On download the light rail routes are found by their type and name, their
route ids are rewritten to BLUE and GREEN, and a small list of every light rail trip (its line and direction) is put
inside the timetable for the live feed reader to use.
"""
import csv
import io
import json
import os
import urllib.request
import zipfile

from .gtfsrt import alerts
from .washington import _last_stops, _vehicles

CITY = {
    "id": "minneapolis", "slug": "minneapolis", "name": "Minneapolis", "system": "METRO light rail",
    "system_long": "METRO light rail (Metro Transit)",
    "agency": "Metro Transit",
    "tz": "America/Chicago", "service_day_start_h": 3,
    "line_word": "Line",                    # "Blue Line"
    "delay_label": "Late trips", "delay_what": "of trips more than 5 minutes behind schedule by their last station seen",
    "gtfs_refresh_days": 1,
    "attribution_label": "Minneapolis data",
    "attribution": "Be it known from Target Field to Union Depot, and on to the Mall of America: all data herein concerning METRO "
                   "light rail, including train positions, trips, timetables and alerts, is obtained from Metro Transit's GTFS and "
                   "GTFS-realtime feeds, published by Metro Transit, a service of the Metropolitan Council, and is used as Metro "
                   "Transit publishes it, subject to any terms it may set. The Site is not affiliated with, endorsed by or sponsored "
                   "by Metro Transit or the Metropolitan Council, and uses no Metro Transit or METRO logo or mark. Line colors appear "
                   "solely to tell the lines apart, and no train is implied to have endorsed anything, not even in July.",
    "sources": [("Metro Transit schedule and realtime data feeds", "https://svc.metrotransit.org/"),
                ("Metro Transit GTFS extensions", "https://www.metrotransit.org/gtfs-extensions")],
    "how_seen": "Once a minute, Metro Transit's live feed reports every light rail train in service: the timetable trip it is "
                "running, its direction, and the platform it is stopped at or heading to.",
    "run_word": "train",
    "agency_short": "Metro Transit", "feed_name": "Metro Transit's live feed", "schedule_name": "Metro Transit's GTFS schedule",
    "delay_short": "of trips late",
    "schedule_note": "Metro Transit publishes its full timetable as a GTFS feed, updated weekly. We download it daily and use the "
                     "timetable for each day.",
    "limits": "Lateness is measured trip by trip, using the trip id in the feed. Whether a train ran is still matched by time at "
              "each station, the same way as every other city. The Blue and Green lines share five stations downtown.",
    # Japanese site
    "feed_name_ja": "メトロトランジットのリアルタイムデータ",
    "schedule_name_ja": "メトロトランジットのGTFS時刻表",
    "delay_label_ja": "遅れた列車",
    "delay_what_ja": "最後に確認した駅で、ダイヤより5分以上遅れていた列車の割合",
    "delay_short_ja": "5分以上の遅れ",
    "how_seen_ja": "メトロトランジットのリアルタイムデータは1分ごとに、運行中のすべてのライトレールの列車について、時刻表上の便、方向、"
                   "停車中または向かっているホームを返します。",
    "limits_ja": "遅れは、データ内の便番号を使って便ごとに測っています。列車が走ったかどうかは、ほかの都市と同じく各駅の時刻で照合しています。"
                 "ブルーラインとグリーンラインは、ダウンタウンの5駅を共用しています。",
    "schedule_note_ja": "メトロトランジットは全時刻表をGTFS形式で公開し、毎週更新しています。毎日ダウンロードし、日ごとにその日の時刻表を使います。",
}

LINES = [
    {"id": "blue",  "name": "Blue",  "color": "#2f8bff", "match": "BLUE"},
    {"id": "green", "name": "Green", "color": "#1fd65a", "match": "GREEN"},
]
for L in LINES:
    L["title"] = f"{L['name']} Line"
    L["gtfs"] = [L["match"]]
RAIL_TYPES = ("0", "900")                   # GTFS route types for light rail (basic and extended)

GTFS_URL = "https://svc.metrotransit.org/mtgtfs/gtfs.zip"
BASE = "https://svc.metrotransit.org/mtgtfs/"
FEEDS = {"vehicles": ("vehiclepositions.pb", "VehiclePositions.pb"), "trips": ("tripupdates.pb", "TripUpdates.pb"),
         "alerts": ("alerts.pb", "Alerts.pb")}
UA = {"User-Agent": "timetable-test (neon-avocado.com/transit)"}
INDEX = "tt_rail.json"                      # inside the timetable zip: {"routes": {route id: line}, "trips": {trip id: [line, direction]}}


def configured(cfg):
    return True                               # no key needed


def _get(url, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


_feed_url = {}


def _feed(kind, timeout=20):
    """One of Metro Transit's live feeds. The first file name that answers is remembered."""
    if kind in _feed_url:
        return _get(_feed_url[kind], timeout)
    err = None
    for name in FEEDS[kind]:
        try:
            data = _get(BASE + name, timeout)
            _feed_url[kind] = BASE + name
            return data
        except Exception as e:
            err = e
    raise err


# ---------------------------------------------------------------- timetable
def line_of(row, h):
    """A routes.txt row -> our line id, for light rail routes named Blue or Green."""
    if (row[h["route_type"]] or "").strip() not in RAIL_TYPES:
        return None
    text = " ".join(row[h[c]] for c in ("route_short_name", "route_long_name") if c in h).upper()
    for L in LINES:
        if L["match"] in text:
            return L["id"]
    return None


def rewrite(src_bytes, path):
    """Metro Transit's GTFS -> the same GTFS with light rail route ids rewritten to BLUE and GREEN, plus the list of
    light rail trips."""
    src = zipfile.ZipFile(io.BytesIO(src_bytes))
    rows = list(csv.reader(io.TextIOWrapper(src.open("routes.txt"), "utf-8-sig")))
    h = {c: i for i, c in enumerate(rows[0])}
    routes = {row[h["route_id"]]: line_of(row, h) for row in rows[1:] if row}
    routes = {k: v for k, v in routes.items() if v}
    if set(routes.values()) != {L["id"] for L in LINES}:
        raise RuntimeError(f"Metro Transit timetable: light rail lines found {sorted(set(routes.values()))}")
    new_id = {rid: next(L["match"] for L in LINES if L["id"] == line) for rid, line in routes.items()}
    trips = {}

    def copy(name):
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        r_ = csv.reader(io.TextIOWrapper(src.open(name), "utf-8-sig"))
        head = next(r_)
        i = head.index("route_id")
        ti = head.index("trip_id") if "trip_id" in head else None
        di = head.index("direction_id") if "direction_id" in head else None
        w.writerow(head)
        for row in r_:
            if row and len(row) > i and row[i] in routes:
                if ti is not None:
                    trips[row[ti]] = [routes[row[i]], str(row[di] or "0") if di is not None else "0"]
                row[i] = new_id[row[i]]
            w.writerow(row)
        return out.getvalue()

    tmp = path + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for n in src.namelist():
            if n in ("routes.txt", "trips.txt"):
                z.writestr(n, copy(n))
            elif n != INDEX:
                with src.open(n) as f, z.open(n, "w", force_zip64=True) as g:
                    while True:
                        b = f.read(1 << 20)
                        if not b:
                            break
                        g.write(b)
        z.writestr(INDEX, json.dumps({"routes": routes, "trips": trips}, separators=(",", ":")))
    os.replace(tmp, path)


def download_schedule(cfg, path):
    rewrite(_get(GTFS_URL, timeout=600), path)


_index = {"path": None, "mtime": 0, "routes": {}, "trips": {}}


def _rail(cfg):
    """The light rail routes and trips, from the timetable the server keeps (downloaded here if it isn't there yet)."""
    path = os.path.join(cfg.get("_root", "data"), "gtfs", CITY["id"], "current.zip")
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        download_schedule(cfg, path)
    m = os.path.getmtime(path)
    if _index["path"] != path or _index["mtime"] != m:
        d = json.loads(zipfile.ZipFile(path).read(INDEX))
        _index.update(path=path, mtime=m, routes=d["routes"], trips=d["trips"])
    return _index


# ---------------------------------------------------------------- live trains
def trains(vehicles, last, idx):
    """Vehicles from the live feed -> [line, train, direction, next stop, last stop, 0, trip id], light rail only."""
    out = []
    for trip, stop, status, label in vehicles:
        known = idx["trips"].get(trip["trip_id"])
        line = known[0] if known else idx["routes"].get(trip["route_id"])
        if line:
            d = known[1] if known else str(trip["dir"])
            out.append([line, label or trip["trip_id"], d, stop, last.get(trip["trip_id"], ""), 0, trip["trip_id"]])
    return out


def fetch(cfg):
    idx = _rail(cfg)
    vehicles = _vehicles(_feed("vehicles"))
    try:
        last = _last_stops(_feed("trips", timeout=30))
    except Exception:
        last = {}
    return trains(vehicles, last, idx)


def fetch_alerts(cfg):
    return alerts(_feed("alerts", timeout=30), _rail(cfg)["routes"])


def trip_key(static_trip_id):
    return static_trip_id


def rt_key(trip_id):
    return trip_id
