"""Boston: MBTA subway (Red, Orange, Blue, the four Green Line branches and Mattapan). Live train positions, trip
updates and alerts from the MBTA's GTFS-realtime feeds, schedule from the MBTA's GTFS. No key needed.

The live feed names the timetable trip each train is running, so lateness is measured trip by trip.
Stops come through as platforms ("70061"); scoring rolls them up to stations ("place-alfcl") from the timetable.
"""
import urllib.request

from .gtfsrt import alerts
from .washington import _last_stops, _vehicles

CITY = {
    "id": "boston", "slug": "boston", "name": "Boston", "system": "MBTA subway",
    "agency": "Massachusetts Bay Transportation Authority",
    "tz": "America/New_York", "service_day_start_h": 3,
    "line_word": "Line",
    "delay_label": "Late trips", "delay_what": "of trips more than 5 minutes behind schedule by their last station seen",
    "gtfs_url": "https://cdn.mbta.com/MBTA_GTFS.zip", "gtfs_refresh_days": 1,
    "attribution_label": "Boston data",
    "attribution": "Hear ye, hear ye: all data herein touching upon the subway of the City of Boston and the Commonwealth of "
                   "Massachusetts, including but not limited to train positions, trips, timetables and alerts, whether on the Red, "
                   "Orange, Blue or any of the four lettered branches of the Green Line, or upon the Mattapan trolley, is obtained "
                   "from the MBTA's GTFS and GTFS-realtime feeds and is used under the MBTA's developer terms, as the same may "
                   "be amended from time to time. The Site is not affiliated with, endorsed by or sponsored by the Massachusetts "
                   "Bay Transportation Authority, and makes no claim to any T, logo or line color, which appear, if at all, "
                   "solely to identify services, and which the Site has not, and will not, pahk anywhere.",
    "sources": [("MBTA developer portal", "https://www.mbta.com/developers"),
                ("MBTA GTFS and GTFS-realtime documentation", "https://github.com/mbta/gtfs-documentation")],
    "how_seen": "Once a minute, the MBTA's live feed reports every subway train in service: the timetable trip it is running, "
                "its direction, and the platform it is stopped at or heading to.",
    "run_word": "train",
    "agency_short": "MBTA", "feed_name": "the MBTA's live feed", "schedule_name": "the MBTA's GTFS schedule",
    "delay_short": "of trips late",
    "schedule_note": "The MBTA publishes its full timetable as a GTFS feed, including planned diversions. We download it daily "
                     "and use the timetable for each day.",
    "limits": "Lateness is measured trip by trip, using the trip id in the feed. Whether a train ran is still matched by time at "
              "each station, the same way as every other city. The Green Line's four branches are graded as separate lines.",
    # Japanese site
    "feed_name_ja": 'MBTAのリアルタイムデータ',
    "schedule_name_ja": 'MBTAのGTFS時刻表',
    "delay_label_ja": '遅れた列車',
    "delay_what_ja": '最後に確認した駅で、ダイヤより5分以上遅れていた列車の割合',
    "delay_short_ja": '5分以上の遅れ',
    "how_seen_ja": 'MBTAのリアルタイムデータは1分ごとに、運行中のすべての地下鉄の列車について、時刻表上の便、方向、停車中または向かっているホームを返します。',
    "limits_ja": '遅れは、データ内の便番号を使って便ごとに測っています。列車が走ったかどうかは、ほかの都市と同じく各駅の時刻で照合しています。グリーンラインの4つの支線は、別々の路線として評価しています。',
    "schedule_note_ja": 'MBTAは計画的な迂回運転も含めた全時刻表をGTFS形式で公開しています。毎日ダウンロードし、日ごとにその日の時刻表を使います。',
}

LINES = [
    {"id": "red",      "name": "Red",      "color": "#ff2d4f", "gtfs": ["Red"]},
    {"id": "orange",   "name": "Orange",   "color": "#ff8a1a", "gtfs": ["Orange"]},
    {"id": "blue",     "name": "Blue",     "color": "#2f7bff", "gtfs": ["Blue"]},
    {"id": "green-b",  "name": "Green B",  "color": "#1fd65a", "gtfs": ["Green-B"], "title": "Green Line B"},
    {"id": "green-c",  "name": "Green C",  "color": "#1fd65a", "gtfs": ["Green-C"], "title": "Green Line C"},
    {"id": "green-d",  "name": "Green D",  "color": "#1fd65a", "gtfs": ["Green-D"], "title": "Green Line D"},
    {"id": "green-e",  "name": "Green E",  "color": "#1fd65a", "gtfs": ["Green-E"], "title": "Green Line E"},
    {"id": "mattapan", "name": "Mattapan", "color": "#ff6b7d", "gtfs": ["Mattapan"], "title": "Mattapan Line"},
]
for L in LINES:
    L.setdefault("title", f"{L['name']} Line")
BY_ROUTE = {r: L["id"] for L in LINES for r in L["gtfs"]}
BASE = "https://cdn.mbta.com/realtime/"


def configured(cfg):
    return True                               # no key needed


def _get(name, timeout=20):
    req = urllib.request.Request(BASE + name, headers={"User-Agent": "timetable-test (neon-avocado.com/transit)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch(cfg):
    """Every subway train in service, as [line, train, direction, next stop (platform), last stop, 0, trip id]."""
    vehicles = _vehicles(_get("VehiclePositions.pb"))
    try:
        last = _last_stops(_get("TripUpdates.pb", timeout=30))
    except Exception:
        last = {}
    out = []
    for trip, stop, status, label in vehicles:
        line = BY_ROUTE.get(trip["route_id"])
        if line:
            out.append([line, label or trip["trip_id"], str(trip["dir"]), stop, last.get(trip["trip_id"], ""), 0, trip["trip_id"]])
    return out


def fetch_alerts(cfg):
    return alerts(_get("Alerts.pb", timeout=30), BY_ROUTE)


def trip_key(static_trip_id):
    return static_trip_id


def rt_key(trip_id):
    return trip_id
