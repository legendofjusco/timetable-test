"""Denver: RTD rail, both the light rail lines (D, E, H, L, R, W) and the commuter rail lines (A, B, G, N). Live train
positions, trip updates and alerts from RTD's GTFS-realtime feeds, timetable from RTD's GTFS. No key needed, but the data
is under RTD's licence agreement.

RTD's feeds cover its buses too, and its route ids can change from one timetable to the next. So on download the rail
routes are found by their type and letter, their route ids are rewritten to RAIL-A, RAIL-D and so on, and a small list
of every rail trip (its line and direction) is put inside the timetable for the live feed reader to use.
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
    "id": "denver", "slug": "denver", "name": "Denver", "system": "RTD rail", "system_long": "RTD light rail and commuter rail",
    "agency": "Regional Transportation District",
    "tz": "America/Denver", "service_day_start_h": 3,
    "line_word": "Line",                    # "A Line"
    "delay_label": "Late trips", "delay_what": "of trips more than 5 minutes behind schedule by their last station seen",
    "gtfs_refresh_days": 1,
    "attribution_label": "Denver data",
    "attribution": "Know all riders by these presents, at an altitude of one mile or thereabouts: all data herein concerning RTD "
                   "light rail and commuter rail, including train positions, trips, timetables and alerts, is obtained from the "
                   "Regional Transportation District's GTFS and GTFS-realtime feeds and is used under RTD's licence agreement, as "
                   "the same may be changed by RTD at any time and without notice. RTD owns that data and provides it as is. This "
                   "is an unofficial web site. It is not endorsed by, affiliated with or sponsored by RTD, and the views herein "
                   "are not RTD's. No RTD logo, map or mark appears on this page, and line colors appear solely to tell the lines "
                   "apart, the mountains having declined to comment.",
    "sources": [("RTD GTFS-realtime feeds", "https://www.rtd-denver.com/open-records/open-spatial-information/real-time-feeds"),
                ("RTD GTFS schedule", "https://www.rtd-denver.com/open-records/open-spatial-information/gtfs"),
                ("RTD licence agreement", "https://rtd-denver.com/open-records/open-spatial-information/gtfs-realtime-license-agreement")],
    "how_seen": "Once a minute, RTD's live feed reports every train in service: the timetable trip it is running, its "
                "direction, and the platform it is stopped at or heading to.",
    "run_word": "train",
    "agency_short": "RTD", "feed_name": "RTD's live feed", "schedule_name": "RTD's GTFS schedule",
    "delay_short": "of trips late",
    "schedule_note": "RTD publishes its full timetable as a GTFS feed. We download it daily and use the timetable for each day.",
    "limits": "Lateness is measured trip by trip, using the trip id in the feed. Whether a train ran is still matched by time at "
              "each station, the same way as every other city. Light rail and commuter rail lines are graded the same way.",
    # Japanese site
    "feed_name_ja": "RTDのリアルタイムデータ",
    "schedule_name_ja": "RTDのGTFS時刻表",
    "delay_label_ja": "遅れた列車",
    "delay_what_ja": "最後に確認した駅で、ダイヤより5分以上遅れていた列車の割合",
    "delay_short_ja": "5分以上の遅れ",
    "how_seen_ja": "RTDのリアルタイムデータは1分ごとに、運行中のすべての列車について、時刻表上の便、方向、停車中または向かっているホームを返します。",
    "limits_ja": "遅れは、データ内の便番号を使って便ごとに測っています。列車が走ったかどうかは、ほかの都市と同じく各駅の時刻で照合しています。"
                 "ライトレールと通勤鉄道の路線は同じ方法で評価しています。",
    "schedule_note_ja": "RTDは全時刻表をGTFS形式で公開しています。毎日ダウンロードし、日ごとにその日の時刻表を使います。",
}

LINES = [
    {"id": "a", "name": "A", "color": "#57c1e9"},
    {"id": "b", "name": "B", "color": "#6fcf3c"},
    {"id": "d", "name": "D", "color": "#1fd67a"},
    {"id": "e", "name": "E", "color": "#a06bff"},
    {"id": "g", "name": "G", "color": "#f6b221"},
    {"id": "h", "name": "H", "color": "#2f8bff"},
    {"id": "l", "name": "L", "color": "#ffe03a"},
    {"id": "n", "name": "N", "color": "#d34be0"},
    {"id": "r", "name": "R", "color": "#c4d600"},
    {"id": "w", "name": "W", "color": "#19c6c6"},
]
for L in LINES:
    L["title"] = f"{L['name']} Line"
    L["gtfs"] = [f"RAIL-{L['name']}"]
BY_LETTER = {L["name"]: L["id"] for L in LINES}
RAIL_TYPES = ("0", "2")                     # GTFS route types: light rail, rail

GTFS_URL = "https://www.rtd-denver.com/files/gtfs/google_transit.zip"
BASE = "https://open-data.rtd-denver.com/files/gtfs-rt/rtd/"
UA = {"User-Agent": "timetable-test (neon-avocado.com/transit)"}
INDEX = "tt_rail.json"                      # inside the timetable zip: {"routes": {RTD route id: line}, "trips": {trip id: [line, direction]}}


def configured(cfg):
    return True                               # no key needed


def _get(url, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


# ---------------------------------------------------------------- timetable
def rewrite(src_bytes, path):
    """RTD's GTFS -> the same GTFS with rail route ids rewritten to RAIL-<letter>, plus the list of rail trips."""
    src = zipfile.ZipFile(io.BytesIO(src_bytes))
    rows = list(csv.reader(io.TextIOWrapper(src.open("routes.txt"), "utf-8-sig")))
    h = {c: i for i, c in enumerate(rows[0])}
    routes = {}
    for row in rows[1:]:
        if not row:
            continue
        letter = (row[h["route_short_name"]] or "").strip().upper()
        if row[h["route_type"]].strip() in RAIL_TYPES and letter in BY_LETTER:
            routes[row[h["route_id"]]] = BY_LETTER[letter]
    if len(set(routes.values())) < 6:
        raise RuntimeError(f"RTD timetable: rail lines found {sorted(set(routes.values()))}")
    new_id = {rid: f"RAIL-{line.upper()}" for rid, line in routes.items()}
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
    """The rail routes and trips, from the timetable the server keeps (downloaded here if it isn't there yet)."""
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
    """Vehicles from the live feed -> [line, train, direction, next stop, last stop, 0, trip id], rail only."""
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
    vehicles = _vehicles(_get(BASE + "VehiclePosition.pb"))
    try:
        last = _last_stops(_get(BASE + "TripUpdate.pb", timeout=30))
    except Exception:
        last = {}
    return trains(vehicles, last, idx)


def fetch_alerts(cfg):
    return alerts(_get(BASE + "Alerts.pb", timeout=30), _rail(cfg)["routes"])


def trip_key(static_trip_id):
    return static_trip_id


def rt_key(trip_id):
    return trip_id
