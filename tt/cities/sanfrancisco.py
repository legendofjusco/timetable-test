"""San Francisco Bay Area: BART. Live predictions from BART's GTFS-realtime trip updates, schedule from BART's GTFS,
disruptions from BART's GTFS-realtime alerts. No key needed.

BART's live feed names each train's timetable trip but not its line, so the collector looks the trip up in the
timetable it already keeps. A train's next stop is the first stop its trip update still lists.
BART notes that its Antioch extension (Pittsburg Center, Antioch) reports trips that don't match the timetable, so
Pittsburg Center is left out of the grades (Antioch, a terminal, is never timed anyway).
"""
import csv
import io
import os
import urllib.request
import zipfile

from .gtfsrt import alerts, trip_updates

CITY = {
    "id": "sanfrancisco", "slug": "san-francisco", "name": "San Francisco", "system": "BART",
    "agency": "San Francisco Bay Area Rapid Transit District",
    "tz": "America/Los_Angeles", "service_day_start_h": 3,
    "line_word": "Line",
    "delay_label": "Late trips", "delay_what": "of trips more than 5 minutes behind schedule by their last station seen",
    "gtfs_url": "https://www.bart.gov/dev/schedules/google_transit.zip", "gtfs_refresh_days": 2,
    "exclude_stations": ["PCTR"],
    "attribution_label": "San Francisco data",
    "attribution": "Let it be recorded that all data concerning the San Francisco Bay Area Rapid Transit District, in any of its "
                   "counties, under any of its bays and through any of its tubes, including but not limited to train predictions, "
                   "trips, timetables and service advisories, is obtained from BART's GTFS and GTFS-realtime feeds and is used "
                   "under the BART Developer License Agreement, with gratitude, and with this sentence serving as the shout-out "
                   "BART kindly requests. The Site is not affiliated with or endorsed by BART, uses neither its logo nor its system "
                   "map, and does not, by these presents or any others, claim to know when the next train to Millbrae actually is.",
    "sources": [("BART developer resources", "https://www.bart.gov/schedules/developers"),
                ("BART GTFS schedule", "https://www.bart.gov/schedules/developers/gtfs"),
                ("BART developer notice (real-time feeds)", "https://bart.gov/node/11471"),
                ("BART Developer License Agreement", "https://www.bart.gov/dla")],
    "how_seen": "Once a minute, BART's live feed lists every train's timetable trip and the stops it still has ahead, with "
                "predicted times. A train's next stop is the first one listed.",
    "run_word": "train",
    "agency_short": "BART", "feed_name": "BART's live feed", "schedule_name": "BART's GTFS schedule",
    "delay_short": "of trips late",
    "schedule_note": "BART publishes its timetable as a GTFS feed. We download it every two days and use the timetable for each day.",
    "limits": "Lateness is measured trip by trip, using the trip id in the feed. Whether a train ran is still matched by time at "
              "each station. BART says its Antioch extension reports trips that don't match the timetable, so Pittsburg Center "
              "is left out of the grades.",
    # Japanese site
    "feed_name_ja": 'BARTのリアルタイムデータ',
    "schedule_name_ja": 'BARTのGTFS時刻表',
    "delay_label_ja": '遅れた列車',
    "delay_what_ja": '最後に確認した駅で、ダイヤより5分以上遅れていた列車の割合',
    "delay_short_ja": '5分以上の遅れ',
    "how_seen_ja": 'BARTのリアルタイムデータは1分ごとに、すべての列車の時刻表上の便と、この先の停車駅を予測時刻つきで返します。最初に挙がっている駅が、その列車の次の駅です。',
    "limits_ja": '遅れは、データ内の便番号を使って便ごとに測っています。列車が走ったかどうかは、各駅の時刻で照合しています。BARTによると、アンティオック延伸区間は時刻表と合わない便を報告するため、ピッツバーグ・センター駅は評価から除いています。',
    "schedule_note_ja": 'BARTは時刻表をGTFS形式で公開しています。2日ごとにダウンロードし、日ごとにその日の時刻表を使います。',
}

LINES = [
    {"id": "yellow", "name": "Yellow", "color": "#ffe23a", "gtfs": ["1", "2"]},
    {"id": "orange", "name": "Orange", "color": "#ff8a1a", "gtfs": ["3", "4"]},
    {"id": "green",  "name": "Green",  "color": "#1fd65a", "gtfs": ["5", "6"]},
    {"id": "red",    "name": "Red",    "color": "#ff2d4f", "gtfs": ["7", "8"]},
    {"id": "blue",   "name": "Blue",   "color": "#2fa8ff", "gtfs": ["11", "12"]},
]
for L in LINES:
    L["title"] = f"{L['name']} Line"
BY_ROUTE = {r: L["id"] for L in LINES for r in L["gtfs"]}
BASE = "https://api.bart.gov/gtfsrt/"
_trips = {"path": None, "mtime": 0, "map": {}}


def configured(cfg):
    return True                               # no key needed


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "timetable-test (neon-avocado.com/transit)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _trip_lines(cfg):
    """trip id -> (line, direction), from the timetable the server keeps (downloaded here if it isn't there yet)."""
    path = os.path.join(cfg.get("_root", "data"), "gtfs", CITY["id"], "current.zip")
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = _get(CITY["gtfs_url"], timeout=120)
        with open(path + ".part", "wb") as f:
            f.write(data)
        os.replace(path + ".part", path)
    m = os.path.getmtime(path)
    if _trips["path"] != path or _trips["mtime"] != m:
        out = {}
        with zipfile.ZipFile(path) as z:
            for r in csv.DictReader(io.TextIOWrapper(z.open("trips.txt"), encoding="utf-8-sig")):
                line = BY_ROUTE.get(r["route_id"])
                if line:
                    out[r["trip_id"]] = (line, str(r.get("direction_id") or "0"))
        _trips.update(path=path, mtime=m, map=out)
    return _trips["map"]


def fetch(cfg):
    """Every train with a trip update, as [line, train, direction, next stop (platform), last stop, 0, trip id]."""
    lines = _trip_lines(cfg)
    out = []
    for trip, stops in trip_updates(_get(BASE + "tripupdate.aspx")):
        hit = lines.get(trip["trip_id"])
        if hit and stops:
            out.append([hit[0], trip["trip_id"], hit[1], stops[0], stops[-1], 0, trip["trip_id"]])
    return out


def fetch_alerts(cfg):
    return alerts(_get(BASE + "alerts.aspx"), BY_ROUTE)


def trip_key(static_trip_id):
    return static_trip_id


def rt_key(trip_id):
    return trip_id
