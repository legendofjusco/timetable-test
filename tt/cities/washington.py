"""Washington DC: WMATA rail. Live data from WMATA's GTFS-realtime rail feeds (needs a free key), schedule from
WMATA's rail GTFS (same key), disruptions from WMATA's GTFS-realtime rail alerts.

The live feed names the exact timetable trip each train is running, so lateness is measured trip by trip.
Stops come through as platforms ("PF_A01_1"); scoring rolls them up to stations ("STN_A01_C01") from the timetable.
"""
import os
import time
import urllib.request

from .newyork import _fields                 # the same small protobuf reader

CITY = {
    "id": "washington", "slug": "washington-dc", "name": "Washington DC", "system": "WMATA rail",
    "agency": "Washington Metropolitan Area Transit Authority",
    "tz": "America/New_York", "service_day_start_h": 3,
    "line_word": "Line",                    # "Red Line"
    "delay_label": "Late trips", "delay_what": "of trips more than 5 minutes behind schedule by their last station seen",
    "gtfs_url": "https://api.wmata.com/gtfs/rail-gtfs-static.zip", "gtfs_refresh_days": 2,
    "attribution_label": "Washington DC data",
    "attribution": "Know all persons by these presents that any and all data pertaining to rail service in the District of Columbia, the "
                   "State of Maryland and the Commonwealth of Virginia, including but not limited to train positions, train numbers, trips, "
                   "timetables and service alerts, is obtained from WMATA's GTFS and GTFS-realtime rail feeds and is used under WMATA's "
                   "Transit Data Terms of Use, as the same may be amended, revised or revoked by WMATA at any time and for any reason or "
                   "no reason. The Site is not affiliated with, endorsed by or sponsored by the Washington Metropolitan Area Transit "
                   "Authority, and claims no ownership of, authorship of or superiority over WMATA's data, which remains WMATA's, and "
                   "which is the authoritative source in all matters, including those touched upon herein. No WMATA logo, mark or "
                   "confusingly similar variant thereof appears on this page, and none shall, so help us.",
    # WMATA's developer agreement asks for this sentence, in bold, near its data, with a link to its rider tools
    "notice_html": '<b>WMATA Transit information provided on this site is subject to change without notice. '
                   'For the most current information, please <a href="https://www.wmata.com/ridertools">click here</a>.</b>',
    "sources": [("WMATA developer portal", "https://developer.wmata.com/"),
                ("WMATA rail GTFS and GTFS-realtime feeds", "https://developer.wmata.com/docs/services/gtfs/"),
                ("WMATA Transit Data Terms of Use", "https://developer.wmata.com/license")],
    "how_seen": "Once a minute, WMATA's rail feeds report every train in service: the timetable trip it is running, its direction, "
                "and the platform it is stopped at or heading to.",
    "run_word": "train",
    "agency_short": "WMATA", "feed_name": "WMATA's live feed", "schedule_name": "WMATA's rail GTFS schedule",
    "delay_short": "of trips late",
    "schedule_note": "WMATA publishes its rail timetable as a GTFS feed. We download it every two days and use the timetable for each day.",
    "limits": "Lateness is measured trip by trip, using the trip id in the feed. Whether a train ran is still matched by time at each "
              "station, the same way as every other city. The feed reports platforms, which are rolled up to stations using the timetable.",
    # Japanese site
    "feed_name_ja": 'WMATAのリアルタイムデータ',
    "schedule_name_ja": 'WMATAの鉄道GTFS時刻表',
    "delay_label_ja": '遅れた列車',
    "delay_what_ja": '最後に確認した駅で、ダイヤより5分以上遅れていた列車の割合',
    "delay_short_ja": '5分以上の遅れ',
    "how_seen_ja": 'WMATAの鉄道のリアルタイムデータは1分ごとに、運行中のすべての列車について、時刻表上の便、方向、停車中または向かっているホームを返します。',
    "limits_ja": '遅れは、データ内の便番号を使って便ごとに測っています。列車が走ったかどうかは、ほかの都市と同じく各駅の時刻で照合しています。データはホーム単位なので、時刻表を使って駅単位にまとめています。',
    "schedule_note_ja": 'WMATAは鉄道の時刻表をGTFS形式で公開しています。2日ごとにダウンロードし、日ごとにその日の時刻表を使います。',
}

LINES = [
    {"id": "red",    "name": "Red",    "color": "#ff2d4f", "gtfs": ["RED"]},
    {"id": "orange", "name": "Orange", "color": "#ff8a1a", "gtfs": ["ORANGE"]},
    {"id": "silver", "name": "Silver", "color": "#c3c9d2", "gtfs": ["SILVER"]},
    {"id": "blue",   "name": "Blue",   "color": "#2fa8ff", "gtfs": ["BLUE"]},
    {"id": "yellow", "name": "Yellow", "color": "#ffd21a", "gtfs": ["YELLOW"]},
    {"id": "green",  "name": "Green",  "color": "#1fe07a", "gtfs": ["GREEN"]},
]
for L in LINES:
    L["title"] = f"{L['name']} Line"
BY_ROUTE = {r: L["id"] for L in LINES for r in L["gtfs"]}

BASE = "https://api.wmata.com/gtfs/"
# GTFS-realtime Alert.Effect values that mean riders actually lost service; Cause values that mean it was planned
DISRUPTIVE = {1: "No service", 2: "Reduced service", 3: "Significant delays", 4: "Detour", 6: "Modified service"}
PLANNED = {9, 10}                           # maintenance, construction


def configured(cfg):
    k = cfg.get("api_key", "")
    return bool(k) and not k.startswith("PASTE")


def _get(cfg, name, timeout=20):
    req = urllib.request.Request(BASE + name, headers={"api_key": cfg["api_key"],
                                                       "User-Agent": "timetable-test (neon-avocado.com/transit)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def download_schedule(cfg, path):
    """The rail GTFS needs the key in a header, so it can't be fetched as a plain URL."""
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(_get(cfg, "rail-gtfs-static.zip", timeout=300))
    os.replace(tmp, path)


def _trip(b):
    t = {"trip_id": "", "route_id": "", "dir": 0}
    for f, v in _fields(b):
        if f == 1:
            t["trip_id"] = v.decode()
        elif f == 5:
            t["route_id"] = v.decode()
        elif f == 6:
            t["dir"] = v
    return t


def _vehicles(data):
    """-> [(trip, stop id, status, train label)]"""
    out = []
    for f, ent in _fields(data):
        if f != 2:
            continue
        for g, v in _fields(ent):
            if g != 4:
                continue
            trip, stop, status, label = None, "", 2, ""
            for h, w in _fields(v):
                if h == 1:
                    trip = _trip(w)
                elif h == 4:
                    status = w
                elif h == 7:
                    stop = w.decode()
                elif h == 8:                    # VehicleDescriptor: prefer the train number (label) over the car id
                    ids = {k: x.decode() for k, x in _fields(w) if k in (1, 2)}
                    label = ids.get(2) or ids.get(1, "")
            if trip and trip["trip_id"] and stop:
                out.append((trip, stop, status, label))
    return out


def _last_stops(data):
    """trip id -> the last stop still ahead of it, from the trip updates feed."""
    last = {}
    for f, ent in _fields(data):
        if f != 2:
            continue
        for g, v in _fields(ent):
            if g != 3:
                continue
            tid, stop = "", ""
            for h, w in _fields(v):
                if h == 1:
                    tid = _trip(w)["trip_id"]
                elif h == 2:
                    stop = next((x.decode() for k, x in _fields(w) if k == 4), stop)
            if tid:
                last[tid] = stop
    return last


def fetch(cfg):
    """Every train in service, as [line, train, direction, next stop (platform), last stop, 0, trip id].
    A train stopped at a platform hasn't passed it yet, so 'next stop' is that platform until it leaves."""
    vehicles = _vehicles(_get(cfg, "rail-gtfsrt-vehiclepositions.pb"))
    try:
        last = _last_stops(_get(cfg, "rail-gtfsrt-tripupdates.pb"))
    except Exception:
        last = {}
    out = []
    for trip, stop, status, label in vehicles:
        line = BY_ROUTE.get(trip["route_id"])
        if line:
            out.append([line, label or trip["trip_id"], str(trip["dir"]), stop, last.get(trip["trip_id"], ""), 0, trip["trip_id"]])
    return out


def _text(b):
    """First translation of a GTFS-realtime TranslatedString."""
    for f, tr in _fields(b):
        if f == 1:
            return next((x.decode() for k, x in _fields(tr) if k == 1), "")
    return ""


def fetch_alerts(cfg):
    out = []
    for f, ent in _fields(_get(cfg, "rail-gtfsrt-alerts.pb")):
        if f != 2:
            continue
        aid, alert = "", None
        for g, v in _fields(ent):
            if g == 1:
                aid = v.decode()
            elif g == 5:
                alert = v
        if alert is None:
            continue
        routes, cause, effect, head, desc, periods = set(), 0, 0, "", "", []
        for h, w in _fields(alert):
            if h == 1:                                  # active_period: start, end
                p = {k: x for k, x in _fields(w) if k in (1, 2)}
                periods.append((p.get(1, 0), p.get(2, 0)))
            elif h == 5:
                for k, x in _fields(w):
                    if k == 2:
                        routes.add(x.decode())
            elif h == 6:
                cause = w
            elif h == 7:
                effect = w
            elif h == 10:
                head = _text(w)
            elif h == 11:
                desc = _text(w)
        lines = sorted({BY_ROUTE[r] for r in routes if r in BY_ROUTE})
        now = time.time()
        active = not periods or any((a or 0) <= now and (not b or now <= b) for a, b in periods)
        out.append({"id": aid, "headline": desc or head, "impact": DISRUPTIVE.get(effect, head or "Other"), "lines": lines,
                    "significant": bool(lines) and effect in DISRUPTIVE and cause not in PLANNED,
                    "work": bool(lines) and active and effect in DISRUPTIVE and cause in PLANNED})
    return out


def trip_key(static_trip_id):
    return static_trip_id


def rt_key(trip_id):
    return trip_id
