"""Sydney: Sydney Trains (the T lines) and Sydney Metro (M1). Live data from Transport for NSW's GTFS-realtime feeds,
schedules from its GTFS timetables (one for Sydney Trains, one for Metro; both need a free key from the Open Data Hub).

Sydney Trains: the trip updates feed names each train's timetable trip and lists the stops it still has ahead, so a
train's next stop is the first one listed (the vehicle positions feed reports track locations, not stops).
Only trips that are moving are kept: ones in the vehicle positions feed, or already past their first stop.
Sydney Metro: its trip updates list every stop of the trip, so the next stop comes from the vehicle positions feed.

Both timetables are merged into one file, with each route renamed to its line (T1, T2, ... M1), and intercity,
regional and empty trains left out. The Sydney Trains timetable only covers today onwards, so each day is scored
against the copy kept on that day (CITY["schedule_rolls"]).
"""
import csv
import io
import os
import urllib.request
import zipfile

from .gtfsrt import alerts, trip_updates
from .washington import _vehicles

CITY = {
    "id": "sydney", "slug": "sydney", "name": "Sydney", "system": "Sydney Trains + Metro",
    "agency": "Transport for NSW (Sydney Trains and Sydney Metro)",
    "tz": "Australia/Sydney", "service_day_start_h": 3,
    "line_word": "Line",
    "delay_label": "Late trips", "delay_what": "of trips more than 5 minutes behind schedule by their last station seen",
    "gtfs_refresh_days": 1, "schedule_rolls": True,
    # the Sydney Trains feed gives every train the same direction, so each move's direction comes from the stop order
    "direction_from_motion": True,
    "score_version": 2,
    # days scored before stations that expresses run through were left out of the timetable don't count toward the grade
    "first_day": "2026-10-23",                     # raised when scoring changes for this city: the last week is re-scored
    "attribution_label": "Sydney data",
    "attribution": "Be it hereby acknowledged, in the customary manner and with due regard, that all data touching upon rail "
                   "service in Greater Sydney, including but not limited to train positions, trips, timetables and service "
                   "alerts, on any T line, the M1 or any platform thereof, is sourced from Transport for NSW and licensed under "
                   "the Creative Commons Attribution 4.0 International licence. The Site is not affiliated with, endorsed by or "
                   "sponsored by Transport for NSW, Sydney Trains or Sydney Metro, displays none of their logos, and offers no "
                   "opinion whatsoever on which side of the harbour is better.",
    "sources": [("Transport for NSW Open Data Hub", "https://opendata.transport.nsw.gov.au/"),
                ("Realtime vehicle positions v2", "https://opendata.transport.nsw.gov.au/dataset/public-transport-realtime-vehicle-positions-v2"),
                ("Open Data Hub data licence (CC BY 4.0)", "https://opendata.transport.nsw.gov.au/data-licence")],
    "how_seen": "Once a minute, Transport for NSW's live feeds report every Sydney Trains and Metro train in service. For Sydney "
                "Trains, each train's timetable trip and the stops it still has ahead, so its next stop is the first one listed. "
                "For the Metro, the stop each train is at or heading to.",
    "run_word": "train",
    "agency_short": "Transport for NSW", "agency_possessive": "Transport for NSW's",
    "feed_name": "Transport for NSW's live feed", "schedule_name": "Transport for NSW's GTFS timetables",
    "delay_short": "of trips late",
    "schedule_note": "Transport for NSW publishes separate GTFS timetables for Sydney Trains and Sydney Metro, updated as often as "
                     "every day for trackwork. We download both daily and score each day against the timetable published for it.",
    "limits": "Lateness is measured trip by trip, using the trip id in the feed. Whether a train ran is still matched by time at "
              "each station. Only the suburban T lines and the Metro are graded: intercity and regional NSW TrainLink trains "
              "share some of the same tracks but are left out.",
    # Japanese site
    "agency_short_ja": "ニューサウスウェールズ州交通局",
    "feed_name_ja": "ニューサウスウェールズ州交通局のリアルタイムデータ",
    "schedule_name_ja": "ニューサウスウェールズ州交通局のGTFS時刻表",
    "delay_label_ja": "遅れた列車",
    "delay_what_ja": "最後に確認した駅で、ダイヤより5分以上遅れていた列車の割合",
    "delay_short_ja": "5分以上の遅れ",
    "how_seen_ja": "ニューサウスウェールズ州交通局のリアルタイムデータは1分ごとに、運行中のシドニー・トレインズとメトロの全列車を返します。"
                   "シドニー・トレインズは時刻表上の便とこの先の停車駅を返すので、最初に挙がっている駅を次の駅とします。"
                   "メトロは、各列車が停車中または向かっている駅を返します。",
    "limits_ja": "遅れは、データ内の便番号を使って便ごとに測っています。列車が走ったかどうかは、各駅の時刻で照合しています。"
                 "評価するのは近郊のT路線とメトロだけです。同じ線路の一部を走るNSWトレインリンクの都市間列車・地方列車は除いています。",
    "schedule_note_ja": "ニューサウスウェールズ州交通局は、シドニー・トレインズとシドニー・メトロの時刻表をそれぞれGTFS形式で公開しており、"
                        "線路工事に合わせて毎日更新されることもあります。両方を毎日ダウンロードし、各日をその日のために公表された時刻表で採点します。",
}

LINES = [
    {"id": "t1", "name": "T1", "title": "T1 North Shore & Western Line", "color": "#ffa31a", "gtfs": ["T1"]},
    {"id": "t2", "name": "T2", "title": "T2 Leppington & Inner West Line", "color": "#1fb2ff", "gtfs": ["T2"]},
    {"id": "t3", "name": "T3", "title": "T3 Liverpool & Inner West Line", "color": "#ff7a2a", "gtfs": ["T3"]},
    {"id": "t4", "name": "T4", "title": "T4 Eastern Suburbs & Illawarra Line", "color": "#3d7bff", "gtfs": ["T4"]},
    {"id": "t5", "name": "T5", "title": "T5 Cumberland Line", "color": "#ff3fb0", "gtfs": ["T5"]},
    {"id": "t6", "name": "T6", "title": "T6 Lidcombe & Bankstown Line", "color": "#d08a4a", "gtfs": ["T6"]},
    {"id": "t7", "name": "T7", "title": "T7 Olympic Park Line", "color": "#a9b8c8", "gtfs": ["T7"]},
    {"id": "t8", "name": "T8", "title": "T8 Airport & South Line", "color": "#1fd67a", "gtfs": ["T8"]},
    {"id": "t9", "name": "T9", "title": "T9 Northern Line", "color": "#ff3048", "gtfs": ["T9"]},
    {"id": "m1", "name": "M1", "title": "M1 Metro North West & Bankstown Line", "color": "#1fd0c0", "gtfs": ["M1"]},
]
BY_NAME = {L["gtfs"][0]: L["id"] for L in LINES}             # timetable route_short_name -> line
# live feeds and alerts use Transport for NSW's route ids ("APS_1a"); their prefix names the line. The timetable's own
# route list (route_map.txt in the merged file) is checked first, so a new route id is still placed correctly.
PREFIX = {"NSN": "t1", "WST": "t1", "IWL": "t2", "T3": "t3", "ESI": "t4", "CMB": "t5", "T6": "t6", "OLY": "t7",
          "APS": "t8", "NTH": "t9", "SMNW": "m1"}
BASE = "https://api.transport.nsw.gov.au"
FEEDS = {"trains_tu": "/v2/gtfs/realtime/sydneytrains", "trains_vp": "/v2/gtfs/vehiclepos/sydneytrains",
         "metro_vp": "/v2/gtfs/vehiclepos/metro", "metro_tu": "/v2/gtfs/realtime/metro",
         "trains_alerts": "/v2/gtfs/alerts/sydneytrains", "metro_alerts": "/v2/gtfs/alerts/metro",
         "trains_gtfs": "/v1/gtfs/schedule/sydneytrains", "metro_gtfs": "/v2/gtfs/schedule/metro"}
_routes = {"path": None, "mtime": 0, "map": {}}


def configured(cfg):
    k = cfg.get("api_key", "")
    return bool(k) and not k.startswith("PASTE")


def _get(cfg, feed, timeout=20):
    req = urllib.request.Request(BASE + FEEDS[feed], headers={"Authorization": f"apikey {cfg['api_key']}",
                                                             "User-Agent": "timetable-test (neon-avocado.com/transit)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _line_of(route_id, cfg):
    path = os.path.join(cfg.get("_root", "data"), "gtfs", CITY["id"], "current.zip")
    if os.path.exists(path):
        m = os.path.getmtime(path)
        if _routes["path"] != path or _routes["mtime"] != m:
            try:
                with zipfile.ZipFile(path) as z:
                    rows = csv.DictReader(io.TextIOWrapper(z.open("route_map.txt"), encoding="utf-8"))
                    _routes.update(path=path, mtime=m, map={r["route_id"]: r["line"] for r in rows})
            except (KeyError, OSError, zipfile.BadZipFile):
                _routes.update(path=path, mtime=m, map={})
        if route_id in _routes["map"]:
            return _routes["map"][route_id]
    return PREFIX.get(route_id.split("_")[0])


def fetch(cfg):
    """Every Sydney Trains and Metro train in service, as [line, train, direction, next stop (platform), last stop, 0, trip id]."""
    out = []
    # Sydney Trains: the trip updates list the stops still ahead; keep trips that are moving
    moving = {t["trip_id"] for t, *_ in _vehicles(_get(cfg, "trains_vp"))}
    for trip, stops in trip_updates(_get(cfg, "trains_tu", timeout=30)):
        line = _line_of(trip["route_id"], cfg)
        if line and line != "m1" and stops and trip["trip_id"] in moving:
            out.append([line, trip["trip_id"].split(".")[0], str(trip["dir"]), stops[0], stops[-1], 0, trip["trip_id"]])
    # Metro: the next stop from the vehicle positions, the last stop from the trip updates
    try:
        last = {t["trip_id"]: s[-1] for t, s in trip_updates(_get(cfg, "metro_tu")) if s}
    except Exception:
        last = {}
    for trip, stop, status, label in _vehicles(_get(cfg, "metro_vp")):
        if _line_of(trip["route_id"], cfg) == "m1":
            out.append(["m1", label or trip["trip_id"], str(trip["dir"]), stop, last.get(trip["trip_id"], ""), 0, trip["trip_id"]])
    return out


def fetch_alerts(cfg):
    by_route = _AlertRoutes(cfg)
    out = []
    for feed in ("trains_alerts", "metro_alerts"):
        out += alerts(_get(cfg, feed, timeout=30), by_route)
    return out


class _AlertRoutes(dict):
    """route id -> line, for the alerts reader, worked out on demand."""
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg

    def __contains__(self, r):
        return _line_of(r, self.cfg) is not None

    def __getitem__(self, r):
        return _line_of(r, self.cfg)


def download_schedule(cfg, path):
    """Both timetables, merged into one GTFS file holding only the graded lines, with each route renamed to its line.
    Each is trimmed first, then the two are streamed together, so the merge needs little memory."""
    from ..gtfs import trim
    tmpdir = path + ".parts"
    os.makedirs(tmpdir, exist_ok=True)
    parts, route_map = [], {}
    for feed in ("trains_gtfs", "metro_gtfs"):
        raw = os.path.join(tmpdir, feed + ".zip")
        with open(raw, "wb") as f:
            f.write(_get(cfg, feed, timeout=600))
        with zipfile.ZipFile(raw) as z:
            routes = list(csv.DictReader(io.TextIOWrapper(z.open("routes.txt"), encoding="utf-8-sig")))
        keep = {r["route_id"]: r["route_short_name"] for r in routes if r.get("route_short_name") in BY_NAME}
        route_map.update(keep)
        small = os.path.join(tmpdir, feed + "-trim.zip")
        trim(raw, small, list(keep))
        os.remove(raw)
        parts.append(small)
    zs = [zipfile.ZipFile(p) for p in parts]

    def rows(z, name):
        if name not in z.namelist():
            return
        with io.TextIOWrapper(z.open(name), encoding="utf-8-sig", newline="") as f:
            yield from csv.DictReader(f)

    names = sorted({n for z in zs for n in z.namelist()})
    seen_stops, seen_routes = set(), set()
    tmp = path + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
        for name in names:
            head = []
            for z in zs:
                if name in z.namelist():
                    with io.TextIOWrapper(z.open(name), encoding="utf-8-sig", newline="") as f:
                        for h in next(csv.reader(f), []):
                            if h not in head:
                                head.append(h)
            with out.open(name, "w", force_zip64=True) as raw, io.TextIOWrapper(raw, encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, head, lineterminator="\n", extrasaction="ignore")
                w.writeheader()
                for z in zs:
                    for r in rows(z, name):
                        if name in ("routes.txt", "trips.txt"):
                            r["route_id"] = route_map[r["route_id"]]
                            if name == "routes.txt":
                                if r["route_id"] in seen_routes:
                                    continue
                                seen_routes.add(r["route_id"]); r["route_short_name"] = r["route_id"]
                        if name == "stops.txt":             # a station both timetables list (Central) only once
                            if r["stop_id"] in seen_stops:
                                continue
                            seen_stops.add(r["stop_id"])
                            if not r.get("parent_station") and r.get("stop_name", "").endswith(" Station"):
                                r["stop_name"] = r["stop_name"][:-8]    # "Central Station" -> "Central", like other cities
                        w.writerow(r)
        out.writestr("route_map.txt", "route_id,line\n" + "".join(f"{r},{BY_NAME[n]}\n" for r, n in sorted(route_map.items())))
    for z in zs:
        z.close()
    os.replace(tmp, path)
    for f in os.listdir(tmpdir):
        os.remove(os.path.join(tmpdir, f))
    os.rmdir(tmpdir)


def trip_key(static_trip_id):
    return static_trip_id


def rt_key(trip_id):
    return trip_id
