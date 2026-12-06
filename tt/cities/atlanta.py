"""Atlanta: MARTA rail (Red, Gold, Blue and Green lines). Live trains from MARTA's rail real-time arrivals API (needs a
free key), timetable from MARTA's GTFS.

The live data is predictions, not positions: for every train, a predicted arrival at each station ahead, with the train's
number, line, direction and destination. A train's next station is the one with the soonest prediction. Only predictions
MARTA marks as real-time are used (the rest are the timetable, not a train).
"""
import collections
import io
import json
import re
import urllib.request
import zipfile

CITY = {
    "id": "atlanta", "slug": "atlanta", "name": "Atlanta", "system": "MARTA rail", "system_long": "MARTA rail",
    "agency": "Metropolitan Atlanta Rapid Transit Authority",
    "tz": "America/New_York", "service_day_start_h": 3,
    "line_word": "Line",                    # "Red Line"
    # lateness from MARTA's own DELAY figure, collected from the evening of November 30, 2026: days before December 1
    # aren't counted for lateness
    "delays_from": "2026-12-01",
    "delay_label": "Late trains",
    "delay_what": "of trains MARTA's live data showed more than 5 minutes late at any point. MARTA's figure sometimes holds "
                  "values that can't be right, such as a train 78 minutes early. Values more than 5 minutes early or more than "
                  "60 minutes late are left out. Measured from December 1, 2026",
    "gtfs_refresh_days": 1,
    "attribution_label": "Atlanta data",
    "attribution": "Let it be known throughout the five-county realm that all data herein concerning MARTA rail, including train "
                   "arrival predictions and timetables, is obtained from the Metropolitan Atlanta Rapid Transit Authority's rail "
                   "real-time arrivals service and GTFS schedule and is used under MARTA's developer terms, as the same may be "
                   "amended from time to time. The Site is not affiliated with, endorsed by or sponsored by MARTA, and uses no MARTA "
                   "name, logo or mark except to say plainly whose trains these are. Line colors appear solely to tell the lines "
                   "apart, and no train, station or Peachtree of any description is implied to have endorsed anything.",
    "sources": [("MARTA app developer resources", "https://itsmarta.com/app-developer-resources.aspx"),
                ("MARTA GTFS schedule", "https://itsmarta.com/google_transit_feed/google_transit.zip")],
    "how_seen": "Once a minute, MARTA's rail real-time arrivals service gives a predicted arrival for every train at every "
                "station ahead of it. Each train's next station is the one it's predicted to reach first.",
    "run_word": "train",
    "agency_short": "MARTA", "feed_name": "MARTA's live arrivals", "schedule_name": "MARTA's GTFS schedule",
    "delay_short": "late by MARTA's figure",
    "schedule_note": "MARTA publishes its timetable as a GTFS feed. We download it daily and use the timetable for each day.",
    "limits": "The live data is predictions, not positions, and doesn't say which timetable trip a train is running, so trains "
              "are matched to the timetable by time at each station. Predictions MARTA doesn't mark as real-time are left out. "
              "Late trains use MARTA's own delay figure, which sometimes holds values that can't be right, such as a train 78 "
              "minutes early. Those are left out.",
    # Japanese site
    "feed_name_ja": "MARTAのリアルタイム到着予測",
    "schedule_name_ja": "MARTAのGTFS時刻表",
    "delay_label_ja": "遅れた列車",
    "delay_what_ja": "MARTAのリアルタイムデータで、一度でも5分を超える遅れと示された列車の割合。MARTAの数字には、78分の早着のようにありえない値が含まれることがあり、"
                     "5分を超える早着や60分を超える遅れの値は除外しています。2026年12月1日から計測",
    "delay_short_ja": "5分超の遅れ（MARTAの数字）",
    "how_seen_ja": "MARTAの鉄道リアルタイム到着サービスは1分ごとに、運行中のすべての列車について、この先の各駅への到着予測を返します。"
                   "各列車の次の駅は、最も早く到着すると予測された駅です。",
    "limits_ja": "リアルタイムのデータは位置ではなく到着予測で、列車が時刻表のどの便かも示さないため、各駅の時刻で時刻表と照合しています。"
                 "MARTAがリアルタイムと示していない予測は使いません。遅れた列車はMARTA自身の遅れの数字を使いますが、この数字には78分の早着のようなありえない値が含まれることがあり、それらは除外しています。",
    "schedule_note_ja": "MARTAは時刻表をGTFS形式で公開しています。毎日ダウンロードし、日ごとにその日の時刻表を使います。",
}

# route ids in MARTA's GTFS are database numbers that can change from one timetable to the next, so the timetable is
# rewritten on download with these names instead, taken from each route's short name
LINES = [
    {"id": "red",   "name": "Red",   "color": "#ff3b4a", "gtfs": ["RED"]},
    {"id": "gold",  "name": "Gold",  "color": "#e8b923", "gtfs": ["GOLD"]},
    {"id": "blue",  "name": "Blue",  "color": "#2f8bff", "gtfs": ["BLUE"]},
    {"id": "green", "name": "Green", "color": "#1fd65a", "gtfs": ["GREEN"]},
]
for L in LINES:
    L["title"] = f"{L['name']} Line"
BY_NAME = {L["gtfs"][0]: L["id"] for L in LINES}

GTFS_URL = "https://itsmarta.com/google_transit_feed/google_transit.zip"
API = "https://developerservices.itsmarta.com:18096/itsmarta/railrealtimearrivals/developerservices/traindata"
UA = {"User-Agent": "timetable-test (neon-avocado.com/transit)"}

# MARTA's stations (the timetable's parent stations). The live data names stations in words, sometimes the old name
STATIONS = {
    "510001": "ARTS CENTER", "510002": "ASHBY", "510003": "AVONDALE", "510004": "BANKHEAD", "510005": "BROOKHAVEN OGLETHORPE",
    "510006": "CHAMBLEE", "510007": "CIVIC CENTER", "510008": "COLLEGE PARK", "510009": "DECATUR", "510010": "DORAVILLE",
    "510011": "DUNWOODY", "510012": "EAST LAKE", "510013": "EAST POINT", "510014": "EDGEWOOD CANDLER PARK",
    "510015": "FIVE POINTS", "510016": "GEORGIA STATE", "510017": "HAMILTON E HOLMES", "510018": "INDIAN CREEK",
    "510019": "INMAN PARK REYNOLDSTOWN", "510020": "KENSINGTON", "510021": "KING MEMORIAL", "510022": "LAKEWOOD FT MCPHERSON",
    "510023": "LENOX", "510024": "LINDBERGH CENTER", "510025": "MEDICAL CENTER", "510026": "MIDTOWN", "510027": "NORTH AVE",
    "510028": "NORTH SPRINGS", "510029": "OAKLAND CITY", "510030": "SANDY SPRINGS", "510032": "VINE CITY", "510033": "WEST END",
    "510034": "WEST LAKE", "510036": "BUCKHEAD", "510037": "AIRPORT", "510038": "GARNETT", "510039": "SEC DISTRICT",
    "510040": "PEACHTREE CENTER",
}
ALIASES = {"HEHOLMES": "510017", "HAMILTONEHOLMES": "510017", "HOLMES": "510017", "OMNIDOME": "510039", "GWCC": "510039",
           "DOMEGWCCPHILIPSARENACNNCENTER": "510039", "DOMEGWCCSTATEFARMARENACNNCENTER": "510039", "CNNCENTER": "510039",
           "LINDBERGH": "510024", "CANDLERPARK": "510014", "EDGEWOOD": "510014", "INMANPARK": "510019", "LAKEWOOD": "510022",
           "BROOKHAVEN": "510005", "NORTHAVENUE": "510027", "AIRPORTSTATION": "510037", "HARTSFIELDJACKSONAIRPORT": "510037"}


def _key(s):
    return re.sub(r"[^A-Z]", "", re.sub(r"\bSTATION\b", "", (s or "").upper()))


KEYS = {_key(v): k for k, v in STATIONS.items()}
KEYS.update(ALIASES)


def station_id(name):
    """A station as the live data names it ('FIVE POINTS STATION', 'H. E. Holmes') -> the timetable's station id, or the
    name itself if it can't be told."""
    k = _key(name)
    if not k:
        return ""
    if k in KEYS:
        return KEYS[k]
    hits = {v for kk, v in KEYS.items() if kk.startswith(k) or k.startswith(kk)}
    return hits.pop() if len(hits) == 1 else name


def configured(cfg):
    k = cfg.get("api_key", "")
    return bool(k) and not k.startswith("PASTE")


# ---------------------------------------------------------------- timetable
def download_schedule(cfg, path):
    """MARTA's GTFS, with each rail route's id replaced by its short name (RED, GOLD, BLUE, GREEN), so a new timetable
    with renumbered routes still lines up with our lines. Everything else is copied as it is."""
    req = urllib.request.Request(GTFS_URL, headers=UA)
    with urllib.request.urlopen(req, timeout=600) as r:
        src = zipfile.ZipFile(io.BytesIO(r.read()))
    import csv
    rows = list(csv.reader(io.TextIOWrapper(src.open("routes.txt"), "utf-8-sig")))
    h = {c: i for i, c in enumerate(rows[0])}
    rename = {}
    for row in rows[1:]:
        short = (row[h["route_short_name"]] or "").strip().upper()
        if short in BY_NAME and row[h.get("route_type", 0)] == "1":
            rename[row[h["route_id"]]] = short
    if len(rename) < len(LINES):
        raise RuntimeError(f"MARTA timetable: rail routes found {sorted(rename.values())}")

    def rewrite(name):
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        r_ = csv.reader(io.TextIOWrapper(src.open(name), "utf-8-sig"))
        head = next(r_)
        i = head.index("route_id")
        w.writerow(head)
        for row in r_:
            if row and len(row) > i:
                row[i] = rename.get(row[i], row[i])
            w.writerow(row)
        return out.getvalue()

    tmp = path + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for n in src.namelist():
            if n in ("routes.txt", "trips.txt"):
                z.writestr(n, rewrite(n))
            else:
                with src.open(n) as f, z.open(n, "w", force_zip64=True) as g:
                    while True:
                        b = f.read(1 << 20)
                        if not b:
                            break
                        g.write(b)
    import os
    os.replace(tmp, path)


# ---------------------------------------------------------------- live trains
def _get(cfg, timeout=30):
    req = urllib.request.Request(f"{API}?apiKey={cfg['api_key']}", headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except Exception as e:                  # the error must never carry the key into the logs
        raise RuntimeError(f"MARTA traindata: {type(e).__name__} {getattr(e, 'code', '')}".strip()) from None


def _wait(a):
    try:
        return float(a.get("WAITING_SECONDS"))
    except (TypeError, ValueError):
        return 1e9


LATE_S = 300                    # more than 5 minutes behind counts as late
SANE_S = (-300, 3600)           # MARTA's DELAY sometimes holds values that can't be right (78 minutes early): ignored


def delay_s(a):
    """MARTA's DELAY ('T40S') -> seconds behind schedule, or None when missing or not believable."""
    m = re.fullmatch(r"T(-?\d+)S", (a.get("DELAY") or "").strip())
    if not m:
        return None
    v = int(m.group(1))
    return v if SANE_S[0] <= v <= SANE_S[1] else None


def late(xs):
    """A train is late when MARTA's figure for it, on any of its predictions, is more than 5 minutes."""
    return any((v := delay_s(a)) is not None and v > LATE_S for a in xs)


def trains(arr):
    """Predictions -> [line, train, direction, next station, destination, 0, None], one per train."""
    g = collections.defaultdict(list)
    for a in arr:
        line = BY_NAME.get((a.get("LINE") or "").strip().upper())
        tid = (a.get("TRAIN_ID") or "").strip()
        if not line or not tid or str(a.get("IS_REALTIME", "true")).lower() != "true":
            continue
        g[(line, tid)].append(a)
    out = []
    for (line, tid), xs in g.items():
        xs.sort(key=_wait)
        nxt = station_id(xs[0].get("STATION"))
        if not nxt:
            continue
        dest = collections.Counter(station_id(a.get("DESTINATION")) for a in xs).most_common(1)[0][0]
        d = collections.Counter((a.get("DIRECTION") or "").strip().upper() for a in xs).most_common(1)[0][0]
        out.append([line, tid, d, nxt, dest, 1 if late(xs) else 0, None])
    return out


def fetch(cfg):
    return trains(json.loads(_get(cfg)))


def fetch_alerts(cfg):
    return []                               # MARTA publishes no machine-readable rail alerts


def trip_key(static_trip_id):
    return None                             # the live data has no timetable trip ids
