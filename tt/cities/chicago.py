"""Chicago: CTA 'L'. Live positions from CTA Train Tracker (needs a free key), schedule from CTA GTFS,
disruptions from CTA Customer Alerts."""
import json
import urllib.parse
import urllib.request

CITY = {
    "id": "chicago", "slug": "chicago", "name": "Chicago", "system": "CTA 'L'", "agency": "Chicago Transit Authority",
    "tz": "America/Chicago", "service_day_start_h": 3,
    "split_round_trips": True, "direction_from_motion": True,             # Loop lines are filed as round trips through the Loop
    "flip_lines": ["yellow"],               # Train Tracker names Oakton-Skokie as the next stop for whole Yellow trips
    "line_word": "Line",                    # "Red Line"
    "delay_label": "Flagged delayed", "delay_what": "of runs flagged delayed by Train Tracker",
    "gtfs_url": "https://www.transitchicago.com/downloads/sch_data/google_transit.zip", "gtfs_refresh_days": 1,
    "attribution_label": "Chicago data",
    "attribution": 'Be it known to all persons visiting, perusing or otherwise scrolling past this page (hereinafter "Timetable Test," "the Site," or "this collection of glowing rectangles") that any and all data pertaining to rail service in the City of Chicago, County of Cook, State of Illinois, including but not limited to train positions, run numbers, destinations, directions (however changeable), timetables and customer alerts, is obtained from CTA Train Tracker, the CTA GTFS schedule and CTA Customer Alerts, and is used under, pursuant to and in accordance with the CTA Developer License Agreement, as the same may be amended, restated or supplemented from time to time. The Site is not affiliated with, endorsed by, sponsored by or approved by the Chicago Transit Authority, its board, its officers, its employees or any of its \'L\' cars, past, present or future, whether in revenue service, out of service or merely idling at Howard.',
    "sources": [("CTA Train Tracker API", "https://www.transitchicago.com/developers/ttdocs/"),
                ("CTA GTFS schedule", "https://www.transitchicago.com/developers/gtfs/"),
                ("CTA Customer Alerts API", "https://www.transitchicago.com/developers/alerts/"),
                ("CTA Developer License Agreement", "https://www.transitchicago.com/developers/terms/")],
    "how_seen": "Once a minute, CTA Train Tracker reports every 'L' train in service: its run number, direction, next station, "
                "and whether it is flagged delayed.",
    "run_word": "run",
    "agency_short": "CTA", "feed_name": "Train Tracker", "schedule_name": "CTA's GTFS schedule",
    "delay_short": "flagged delayed",
    "schedule_note": "CTA publishes its full timetable as a GTFS feed, refreshed every week or two. We download it daily, so a change for planned work is picked up the next morning, and score each day against the timetable in force that day.",
    "limits": "Train Tracker gives run numbers, not timetable trip ids, so trains are matched to the schedule by time at each station rather than one-to-one by trip. Train Tracker's direction codes change partway through Loop trips, so direction is worked out from the order of stops instead.",
    # Japanese site
    "feed_name_ja": 'Train Tracker',
    "schedule_name_ja": 'CTAのGTFS時刻表',
    "delay_label_ja": '遅延表示',
    "delay_what_ja": 'Train Trackerで「遅延」と表示された列車の割合',
    "delay_short_ja": '遅延表示',
    "how_seen_ja": 'CTAのTrain Trackerは1分ごとに、運行中のすべての「L」の列車について、運行番号、方向、次の駅、「遅延」表示の有無を返します。',
    "limits_ja": 'Train Trackerが返すのは運行番号で、時刻表の便番号ではありません。そのため列車と時刻表は、便ごとに1対1ではなく、各駅の時刻で照合しています。また、ループを回る列車は途中で方向コードが変わるため、方向は通過した駅の順序から判断しています。',
    "schedule_note_ja": 'CTAは全時刻表をGTFS形式で公開し、1〜2週間ごとに更新しています。毎日ダウンロードするので、計画工事による変更も翌朝には反映され、各日をその日に有効だった時刻表で採点します。',
}

LINES = [
    {"id": "red",    "name": "Red",    "color": "#ff2d55", "rt": ["red"],  "gtfs": ["Red"]},
    {"id": "blue",   "name": "Blue",   "color": "#20b6ff", "rt": ["blue"], "gtfs": ["Blue"]},
    {"id": "brown",  "name": "Brown",  "color": "#d69a5c", "rt": ["brn"],  "gtfs": ["Brn"]},
    {"id": "green",  "name": "Green",  "color": "#22f08c", "rt": ["g"],    "gtfs": ["G"]},
    {"id": "orange", "name": "Orange", "color": "#ff6a14", "rt": ["org"],  "gtfs": ["Org"]},
    {"id": "pink",   "name": "Pink",   "color": "#ff5cc8", "rt": ["pink"], "gtfs": ["Pink"]},
    {"id": "purple", "name": "Purple", "color": "#9a5cff", "rt": ["p"],    "gtfs": ["P"]},
    {"id": "yellow", "name": "Yellow", "color": "#ffe23a", "rt": ["y"],    "gtfs": ["Y"]},
]
for L in LINES:
    L["title"] = f"{L['name']} Line"

ALERT_ROUTE = {"Red": "red", "Blue": "blue", "Brn": "brown", "G": "green", "Org": "orange", "P": "purple", "Pexp": "purple", "Pink": "pink", "Y": "yellow"}
MAJOR_IMPACTS = ("significant delays", "service disruption", "major delays", "suspended", "reroute", "single tracking")

TT_URL = "https://lapi.transitchicago.com/api/1.0/ttpositions.aspx"
ALERTS_URL = "https://www.transitchicago.com/api/1.0/alerts.aspx"


def configured(cfg):
    key = (cfg.get("api_key") or "")
    return bool(key) and not key.startswith("PASTE")


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "timetable-test (neon-avocado.com/transit)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch(cfg):
    """Every train in service, as [line, run, direction, next station, destination, delayed 0/1, trip id or None]."""
    q = urllib.parse.urlencode({"key": cfg["api_key"], "rt": ",".join(r for L in LINES for r in L["rt"]), "outputType": "JSON"})
    data = _get(f"{cfg.get('train_tracker_url', TT_URL)}?{q}")
    ctatt = data.get("ctatt", {})
    if str(ctatt.get("errCd", "0")) not in ("0", ""):
        raise RuntimeError(f"CTA error {ctatt.get('errCd')}: {ctatt.get('errNm')}")
    by_rt = {r: L["id"] for L in LINES for r in L["rt"]}
    out = []
    for route in ctatt.get("route") or []:
        line = by_rt.get(route.get("@name"))
        trains = route.get("train") or []
        if isinstance(trains, dict):
            trains = [trains]
        for t in trains:
            out.append([line, t.get("rn"), t.get("trDr"), t.get("nextStaId"), t.get("destNm"), 1 if t.get("isDly") == "1" else 0, None])
    return out


def fetch_alerts(cfg):
    """Current alerts as {id, headline, impact, significant, work, lines}. Planned work is asked for too, so it can be shown
    as planned work on the line pages. It never counts as a disruption."""
    q = urllib.parse.urlencode({"outputType": "JSON", "activeonly": "true", "planned": "true", "accessibility": "false",
                                "routeid": ",".join(ALERT_ROUTE)})
    data = _get(f"{cfg.get('alerts_url', ALERTS_URL)}?{q}")
    alerts = (data.get("CTAAlerts") or {}).get("Alert") or []
    if isinstance(alerts, dict):
        alerts = [alerts]
    out = []
    for a in alerts:
        svc = (a.get("ImpactedService") or {}).get("Service") or []
        if isinstance(svc, dict):
            svc = [svc]
        imp = (a.get("Impact") or "")
        lines = sorted({ALERT_ROUTE[s.get("ServiceId")] for s in svc if s.get("ServiceType") == "R" and s.get("ServiceId") in ALERT_ROUTE})
        planned = (a.get("SeverityCSS") or "").lower() == "planned" or "planned" in imp.lower()
        out.append({"id": a.get("AlertId"), "headline": a.get("Headline"), "impact": imp, "lines": lines,
                    "significant": not planned and (a.get("MajorAlert") == "1" or any(k in imp.lower() for k in MAJOR_IMPACTS)),
                    "work": bool(lines) and planned})
    return out


def trip_key(static_trip_id):
    return None                     # Train Tracker has no trip ids; delays come from its own flag
