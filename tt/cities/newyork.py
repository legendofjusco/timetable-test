"""New York: MTA subway. Live data from the MTA's GTFS-realtime subway feeds (no key needed),
schedule from the MTA's supplemented GTFS (planned work for the coming week included, refreshed hourly),
disruptions from the MTA subway alerts feed.

The feeds are protobuf; a small reader below decodes just the fields we use, so no extra packages are needed.
"""
import re
import json
import time
import urllib.request

CITY = {
    "id": "newyork", "slug": "new-york", "name": "New York", "system": "MTA Subway", "agency": "MTA New York City Transit",
    "tz": "America/New_York", "service_day_start_h": 3,
    "line_word": "train",                   # "A train"
    "delay_label": "Late trips", "delay_what": "of trips more than 5 minutes behind schedule by their last station seen",
    "gtfs_url": "https://rrgtfsfeeds.s3.amazonaws.com/gtfs_supplemented.zip", "gtfs_refresh_days": 1,
    "attribution_label": "New York data",
    "attribution": "The party of the first part (Timetable Test) acknowledges that all data concerning the subway of the City of New York, State of New York, is derived from the MTA subway GTFS-realtime feeds, the MTA supplemented GTFS schedule and MTA subway alerts, and is used under the MTA's data feed terms and conditions. The Site is not affiliated with or endorsed by the Metropolitan Transportation Authority, New York City Transit or any train thereof, express, local or otherwise. Line letters, numbers and colors appear herein solely, exclusively and for no purpose whatsoever other than to identify services, and no claim to any of them is made, implied, inferred or daydreamed.",
    "sources": [("MTA developer resources", "https://www.mta.info/developers"),
                ("MTA supplemented GTFS (schedule with planned work)", "https://rrgtfsfeeds.s3.amazonaws.com/gtfs_supplemented.zip"),
                ("MTA data feed terms and conditions", "https://www.mta.info/developers/terms-and-conditions")],
    "how_seen": "Once a minute, the MTA's eight subway feeds report every train that has left its terminal: its scheduled trip, "
                "direction and the stops it still has ahead. Trips that are scheduled but have no train assigned are ignored, "
                "so a train only counts once it is really moving.",
    "run_word": "train",
    "agency_short": "MTA", "feed_name": "the MTA feed", "schedule_name": "the MTA's supplemented GTFS schedule",
    "delay_short": "of trips late",
    "schedule_note": "The MTA publishes a supplemented GTFS schedule every hour that already includes the planned work for the coming week, "
                     "so a weekend reroute is graded against the reroute timetable, not the normal one. We download it daily and use the timetable for each day.",
    "limits": "Lateness is measured trip by trip, using the trip id in the feed. Whether a train ran is still matched by time at each station, "
              "the same way as every other city, because trips are sometimes renumbered mid-route.",
    # Japanese site
    "feed_name_ja": 'MTAのリアルタイムデータ',
    "schedule_name_ja": 'MTAの補足版GTFS時刻表',
    "delay_label_ja": '遅れた列車',
    "delay_what_ja": '最後に確認した駅で、ダイヤより5分以上遅れていた列車の割合',
    "delay_short_ja": '5分以上の遅れ',
    "how_seen_ja": 'MTAの地下鉄の8つのリアルタイムデータは1分ごとに、始発駅を出たすべての列車について、時刻表上の便、方向、この先の停車駅を返します。時刻表にあっても列車が割り当てられていない便は無視するため、実際に走り出した列車だけを数えます。',
    "limits_ja": '遅れは、データ内の便番号を使って便ごとに測っています。列車が走ったかどうかは、ほかの都市と同じく各駅の時刻で照合しています。便番号が途中で振り直されることがあるためです。',
    "schedule_note_ja": 'MTAは翌週の計画工事を織り込んだ補足版GTFS時刻表を毎時間公開しています。そのため週末の迂回運転は、通常ではなく迂回時のダイヤと比べて評価されます。毎日ダウンロードし、日ごとにその日の時刻表を使います。',
    "ungraded_note": "The Franklin Av Shuttle isn't graded. The MTA's live data doesn't show its trains, so there is nothing to check its "
                     "timetable against.",
    "ungraded_note_ja": "フランクリン・アベニュー・シャトルは評価していません。MTAのライブデータにこの路線の列車が出てこないため、"
                        "時刻表と照らし合わせることができません。",
}

T = "#ff3b3b"; G = "#1fd65a"; P = "#c94fd8"; B = "#3d7bff"; O = "#ff7a1a"; LI = "#8be04a"; BR = "#c4874a"; GR = "#b8bcc4"; Y = "#ffd21a"; S = "#9aa0aa"
LINES = [
    {"id": "1", "name": "1", "color": T, "gtfs": ["1"]}, {"id": "2", "name": "2", "color": T, "gtfs": ["2"]}, {"id": "3", "name": "3", "color": T, "gtfs": ["3"]},
    {"id": "4", "name": "4", "color": G, "gtfs": ["4"]}, {"id": "5", "name": "5", "color": G, "gtfs": ["5", "5X"]}, {"id": "6", "name": "6", "color": G, "gtfs": ["6", "6X"]},
    {"id": "7", "name": "7", "color": P, "gtfs": ["7", "7X"]},
    {"id": "a", "name": "A", "color": B, "gtfs": ["A"]}, {"id": "c", "name": "C", "color": B, "gtfs": ["C"]}, {"id": "e", "name": "E", "color": B, "gtfs": ["E"]},
    {"id": "b", "name": "B", "color": O, "gtfs": ["B"]}, {"id": "d", "name": "D", "color": O, "gtfs": ["D"]}, {"id": "f", "name": "F", "color": O, "gtfs": ["F", "FX"]},
    {"id": "m", "name": "M", "color": O, "gtfs": ["M"]},
    {"id": "g", "name": "G", "color": LI, "gtfs": ["G"]},
    {"id": "j", "name": "J", "color": BR, "gtfs": ["J"]}, {"id": "z", "name": "Z", "color": BR, "gtfs": ["Z"]},
    {"id": "l", "name": "L", "color": GR, "gtfs": ["L"]},
    {"id": "n", "name": "N", "color": Y, "gtfs": ["N"]}, {"id": "q", "name": "Q", "color": Y, "gtfs": ["Q"]}, {"id": "r", "name": "R", "color": Y, "gtfs": ["R"]},
    {"id": "w", "name": "W", "color": Y, "gtfs": ["W"]},
    {"id": "s42", "name": "S", "color": S, "gtfs": ["GS"], "title": "42 St Shuttle"},
    {"id": "srp", "name": "S", "color": S, "gtfs": ["H"], "title": "Rockaway Park Shuttle"},
]
for L in LINES:
    L.setdefault("title", f"{L['name']} train")
BY_ROUTE = {r: L["id"] for L in LINES for r in L["gtfs"]}

BASE = "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2F"
FEEDS = ["gtfs", "gtfs-ace", "gtfs-bdfm", "gtfs-g", "gtfs-jz", "gtfs-nqrw", "gtfs-l"]
ALERTS_URL = "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/camsys%2Fsubway-alerts.json"
SIGNIFICANT = ("delays", "suspend", "reroute", "no trains", "express to local", "local to express", "boarding change", "slow speeds")


def configured(cfg):
    return True                      # the MTA feeds need no key


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "timetable-test (neon-avocado.com/transit)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def parent(stop_id):
    """Platform stop 'A27N' -> station 'A27'."""
    return stop_id[:-1] if stop_id and stop_id[-1] in "NS" else stop_id


def direction(trip_id):
    """'071450_A..N55R' -> 'N'. Shuttles use a single dot: '115100_FS.N01R' -> 'N'."""
    m = re.search(r"\.\.?([NS])", trip_id or "")
    return m.group(1) if m else None


# ---- a minimal protobuf reader for GTFS-realtime with the MTA's extension ----
# Field numbers from gtfs-realtime.proto and nyct-subway.proto:
#   FeedMessage: entity=2 · FeedEntity: trip_update=3, vehicle=4 · TripUpdate: trip=1, stop_time_update=2
#   StopTimeUpdate: stop_id=4 · TripDescriptor: trip_id=1, route_id=5, nyct_trip_descriptor=1001
#   NyctTripDescriptor: train_id=1, is_assigned=2 · VehiclePosition: trip=1, stop_id=7, timestamp=5
def _varint(b, i):
    n = shift = 0
    while True:
        c = b[i]; i += 1
        n |= (c & 0x7F) << shift
        if c < 0x80:
            return n, i
        shift += 7


def _fields(b):
    """Yield (field number, value) for one message; length-delimited values come back as bytes."""
    i, end = 0, len(b)
    while i < end:
        key, i = _varint(b, i)
        f, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(b, i)
        elif wt == 2:
            ln, i = _varint(b, i); v = b[i:i + ln]; i += ln
        elif wt == 1:
            v = b[i:i + 8]; i += 8
        elif wt == 5:
            v = b[i:i + 4]; i += 4
        else:
            raise ValueError(f"unsupported wire type {wt}")
        yield f, v


def _trip(b):
    t = {"trip_id": "", "route_id": "", "train_id": "", "is_assigned": False}
    for f, v in _fields(b):
        if f == 1:
            t["trip_id"] = v.decode()
        elif f == 5:
            t["route_id"] = v.decode()
        elif f == 1001:
            for g, w in _fields(v):
                if g == 1:
                    t["train_id"] = w.decode()
                elif g == 2:
                    t["is_assigned"] = bool(w)
    return t


def parse_feed(data):
    """-> (trip updates {trip_id: (trip, [stop ids])}, vehicles {trip_id: (stop id, timestamp)})"""
    updates, vehicles = {}, {}
    for f, ent in _fields(data):
        if f != 2:
            continue
        for g, v in _fields(ent):
            if g == 3:
                trip, stops = None, []
                for h, w in _fields(v):
                    if h == 1:
                        trip = _trip(w)
                    elif h == 2:
                        sid = next((x.decode() for k, x in _fields(w) if k == 4), "")
                        if sid:
                            stops.append(sid)
                if trip:
                    updates[trip["trip_id"]] = (trip, stops)
            elif g == 4:
                trip, stop, ts = None, "", 0
                for h, w in _fields(v):
                    if h == 1:
                        trip = _trip(w)
                    elif h == 7:
                        stop = w.decode()
                    elif h == 5:
                        ts = w
                if trip:
                    vehicles[trip["trip_id"]] = (stop, ts)
    return updates, vehicles


def fetch(cfg):
    """Every train actually moving, as [line, train, direction, next station, last stop, 0, trip id]."""
    out, errors, now = [], [], time.time()
    for feed in cfg.get("feeds", FEEDS):
        try:
            updates, vehicles = parse_feed(_get(BASE + feed))
        except Exception as e:
            errors.append(f"{feed}: {e}")
            continue
        for tid, (trip, stops) in updates.items():
            v = vehicles.get(tid)
            if v is None or (v[1] and v[1] > now + 60):
                continue                                         # not underway yet
            if not trip["is_assigned"]:
                continue                                         # scheduled, but no train assigned: don't count it
            line = BY_ROUTE.get(trip["route_id"])
            if not line:
                continue
            nxt = parent(stops[0]) if stops else parent(v[0])
            if not nxt:
                continue
            out.append([line, trip["train_id"].strip() or tid, direction(tid) or "?", nxt, parent(stops[-1]) if stops else nxt, 0, tid])
    if errors and not out:
        raise RuntimeError("; ".join(errors)[:300])
    return out


def fetch_alerts(cfg):
    data = json.loads(_get(cfg.get("alerts_url", ALERTS_URL)).decode("utf-8"))
    out = []
    for ent in data.get("entity", []):
        a = ent.get("alert") or {}
        merc = next((v for k, v in a.items() if "mercury_alert" in k), {}) or {}
        kind = merc.get("alert_type") or ""
        head = next((t.get("text") for t in (a.get("header_text") or {}).get("translation", []) if t.get("language", "en") in ("en", "")), "")
        lines = sorted({BY_ROUTE[e["route_id"]] for e in a.get("informed_entity", []) if e.get("route_id") in BY_ROUTE})
        planned = kind.lower().startswith("planned")
        now = time.time()
        periods = [(int(p.get("start") or 0), int(p.get("end") or 0)) for p in a.get("active_period", []) or []]
        active = not periods or any(s <= now and (not e or now <= e) for s, e in periods)
        out.append({"id": ent.get("id"), "headline": head, "impact": kind, "lines": lines,
                    "significant": bool(lines) and not planned and any(k in kind.lower() for k in SIGNIFICANT),
                    "work": bool(lines) and planned and active})
    return out


def trip_key(static_trip_id):
    """Static 'AFA25GEN-A057-Weekday-00_071450_A..N55R' and live '071450_A..N55R' share '071450_A..N'."""
    part = static_trip_id.split("_", 1)[1] if static_trip_id.count("_") >= 2 else static_trip_id
    return rt_key(part)


def rt_key(trip_id):
    if ".." not in (trip_id or ""):
        return trip_id
    a, b = trip_id.split("..", 1)
    return f"{a}..{b[:1]}"
