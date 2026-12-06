"""London: the Underground. Live positions from TfL's Unified API arrival predictions (needs a free key), timetable from
TfL's weekly Journey Planner timetables (TransXChange, converted here to GTFS so the rest of the code reads it like any
other city), disruptions from the Unified API's line status.

The live data is predictions, not positions: for every train, a predicted arrival at each station ahead. A train's next
station is the one with the soonest prediction. Train numbers aren't unique (two District trains can share one, and many
Metropolitan trains show "000"), so predictions are grouped into trains by number and by the train's own description of
where it is, and trains that share a number are told apart from one minute to the next by where they were.
"""
import collections
import csv
import datetime
import gzip
import hashlib
import io
import json
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

CITY = {
    "id": "london", "slug": "london", "name": "London", "system": "Underground", "system_long": "London Underground",
    "agency": "Transport for London",
    "tz": "Europe/London", "service_day_start_h": 4,
    "direction_from_motion": True,          # the feed often leaves a train's direction blank
    "line_word": "line",                    # "Central line"
    "no_delay_flag": True,
    "score_version": 3,                     # 1: Circle trains TfL files as Hammersmith & City, closures, late first sightings
                                            # 2: days with a Circle timetable and no Hammersmith & City timetable
                                            # 3: Circle trains filed as Hammersmith & City in either direction
    # TfL often has no prediction for a train until it is a few stations out from where it started (District trains
    # from Wimbledon): a train first seen up to four stations out passed the stations before it
    "backfill_max": 4,
    # the Waterloo & City line runs between two stations only, so no train ever passes a station mid-trip to be counted
    "ungraded_note": "The Waterloo & City line isn't graded. It runs between two stations with nothing in between, "
                     "so there is no station along the way to check its trains against the timetable.",
    "ungraded_note_ja": "ウォータールー&シティ線は評価していません。途中駅のない2駅間の路線のため、時刻表と照らし合わせる途中の駅がありません。",                  # the live data doesn't say which timetable trip a train is, or flag it late
    "delay_label": "Late trains", "delay_what": "not measured, because TfL's live data doesn't say which timetable trip a train is running",
    "gtfs_refresh_days": 1,
    "attribution_label": "London data",
    "attribution": "Powered by TfL Open Data. Be it hereby acknowledged, declared and solemnly set down that all data concerning the "
                   "London Underground herein, including train predictions, line status and timetables, is obtained from Transport "
                   "for London's Unified API and Journey Planner timetables and is used under TfL's Transport Data Service terms "
                   "and conditions, as the same may be revised by TfL at any time and without notice. The Site is not affiliated "
                   "with, endorsed by or sponsored by Transport for London, the Mayor of London or any train, platform, escalator "
                   "or announcement asking passengers to mind the gap. No TfL roundel, logo, mark or typeface appears on this page, "
                   "nor shall any, howsoever tempting.",
    "sources": [("TfL Unified API", "https://api.tfl.gov.uk/"),
                ("TfL Journey Planner timetables (TransXChange)", "https://api.tfl.gov.uk/journey-planner-timetables.zip"),
                ("TfL Transport Data Service terms and conditions", "https://tfl.gov.uk/corporate/terms-and-conditions/transport-data-service")],
    "how_seen": "Once a minute, TfL's Unified API gives a predicted arrival for every Tube train at every station ahead of it. "
                "Each train's next station is the one it's predicted to reach first.",
    "run_word": "train",
    "agency_short": "TfL", "feed_name": "TfL's live predictions", "schedule_name": "TfL's Journey Planner timetable",
    "delay_short": "late (not measured)",
    "schedule_note": "TfL publishes the Tube timetable every week as TransXChange files, with separate timetables for days with "
                     "planned work. We download it daily, convert it, and score each day against the timetable for that date.",
    "limits": "TfL's timetable gives times to the minute. The live data is predictions, not positions, and train numbers "
              "aren't unique, so trains are told apart by number and position, and matched to the timetable by time at each station.",
    # Japanese site
    "feed_name_ja": "TfLのリアルタイム予測",
    "schedule_name_ja": "TfLの経路検索用時刻表",
    "delay_label_ja": "遅れた列車",
    "delay_what_ja": "TfLのリアルタイムデータは列車が時刻表のどの便かを示さないため、計測していません",
    "delay_short_ja": "5分以上の遅れ",
    "how_seen_ja": "TfLのUnified APIは1分ごとに、運行中のすべての地下鉄の列車について、この先の各駅への到着予測を返します。"
                   "各列車の次の駅は、最も早く到着すると予測された駅です。",
    "limits_ja": "TfLの時刻表は分単位です。リアルタイムのデータは位置ではなく到着予測で、列車番号も重複するため、番号と位置で列車を区別し、"
                 "各駅の時刻で時刻表と照合しています。",
    "schedule_note_ja": "TfLは地下鉄の時刻表を毎週TransXChange形式で公開しており、計画工事の日には別の時刻表があります。"
                        "毎日ダウンロードして変換し、各日をその日の時刻表で採点します。",
}

LINES = [
    {"id": "bakerloo",         "name": "Bakerloo",             "color": "#c8702a", "code": "BAK"},
    {"id": "central",          "name": "Central",              "color": "#ff3b3b", "code": "CEN"},
    {"id": "circle",           "name": "Circle",               "color": "#ffd21a", "code": "CIR"},
    {"id": "district",         "name": "District",             "color": "#1fd65a", "code": "DIS"},
    {"id": "hammersmith-city", "name": "Hammersmith & City",   "color": "#ff8fb8", "code": "HAM"},
    {"id": "jubilee",          "name": "Jubilee",              "color": "#a9b6c6", "code": "JUB"},
    {"id": "metropolitan",     "name": "Metropolitan",         "color": "#d0428f", "code": "MET"},
    {"id": "northern",         "name": "Northern",             "color": "#e8ecf2", "code": "NTN"},
    {"id": "piccadilly",       "name": "Piccadilly",           "color": "#3b6bff", "code": "PIC"},
    {"id": "victoria",         "name": "Victoria",             "color": "#29c4ff", "code": "VIC"},
]
for L in LINES:
    L["title"] = f"{L['name']} line"
    L["gtfs"] = [L["id"]]
BY_CODE = {L["code"]: L["id"] for L in LINES}
LINE_IDS = {L["id"] for L in LINES}

API = "https://api.tfl.gov.uk/"
UA = {"User-Agent": "timetable-test (neon-avocado.com/transit)"}


def configured(cfg):
    k = cfg.get("api_key", "")
    return bool(k) and not k.startswith("PASTE")


def _get(cfg, path, timeout=30):
    sep = "&" if "?" in path else "?"
    req = urllib.request.Request(f"{API}{path}{sep}app_key={cfg['api_key']}", headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except Exception as e:                  # the error must never carry the key into the logs
        raise RuntimeError(f"TfL {path.split('?')[0]}: {type(e).__name__} {getattr(e, 'code', '')}".strip()) from None


# ---------------------------------------------------------------- timetable: TransXChange -> GTFS
NS = {"t": "http://www.transxchange.org.uk/"}
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DAY_GROUPS = {"MondayToFriday": range(0, 5), "MondayToSaturday": range(0, 6), "MondayToSunday": range(0, 7),
              "Weekend": (5, 6), "NotSaturday": (0, 1, 2, 3, 4, 6)}


def _easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    return datetime.date(y, (h + l - 7 * m + 114) // 31, (h + l - 7 * m + 114) % 31 + 1)


def bank_holidays(y):
    """England and Wales bank holidays by TransXChange name, with weekend ones moved to the next weekday."""
    D = datetime.date
    first_mon = lambda m: next(D(y, m, d) for d in range(1, 8) if D(y, m, d).weekday() == 0)
    last_mon = lambda m: max(D(y, m, d) for d in range(1, 32) if _valid(y, m, d) and D(y, m, d).weekday() == 0)
    e = _easter(y)
    xmas, boxing = D(y, 12, 25), D(y, 12, 26)
    sub = {}
    if xmas.weekday() >= 5 or boxing.weekday() >= 5:      # weekend Christmas: the holidays move to the next weekdays
        free = [x for x in (D(y, 12, 27), D(y, 12, 28)) if x.weekday() < 5]
        if xmas.weekday() >= 5:
            sub["ChristmasDayHoliday"] = free.pop(0)
        if boxing.weekday() >= 5 and free:
            sub["BoxingDayHoliday"] = free.pop(0)
    ny = D(y, 1, 1)
    if ny.weekday() >= 5:
        sub["NewYearsDayHoliday"] = ny + datetime.timedelta(days=7 - ny.weekday())
    out = {"NewYearsDay": ny, "GoodFriday": e - datetime.timedelta(days=2), "EasterMonday": e + datetime.timedelta(days=1),
           "MayDay": first_mon(5), "SpringBank": last_mon(5), "LateSummerBankHolidayNotScotland": last_mon(8),
           "ChristmasDay": xmas, "BoxingDay": boxing, "ChristmasEve": D(y, 12, 24), "NewYearsEve": D(y, 12, 31)}
    out.update(sub)
    return out


def _valid(y, m, d):
    try:
        datetime.date(y, m, d)
        return True
    except ValueError:
        return False


REAL_HOLIDAYS = ("NewYearsDay", "GoodFriday", "EasterMonday", "MayDay", "SpringBank", "LateSummerBankHolidayNotScotland",
                 "ChristmasDay", "BoxingDay", "ChristmasDayHoliday", "BoxingDayHoliday", "NewYearsDayHoliday")


def _holiday_dates(names, years):
    out = set()
    for y in years:
        bh = bank_holidays(y)
        for n in names:
            if n in ("AllBankHolidays", "AllHolidaysExceptChristmas"):
                out |= {bh[k] for k in REAL_HOLIDAYS if k in bh and not (n == "AllHolidaysExceptChristmas" and k.startswith("Christmas"))}
            elif n == "Christmas":
                out |= {bh["ChristmasDay"], bh["BoxingDay"]}
            elif n in bh:
                out.add(bh[n])
    return out


def _dur(s):
    """'PT2M', 'PT1M30S' -> seconds."""
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", (s or "").strip())
    return (int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)) if m else 0


def _ranges(el):
    """DateRange elements under el -> ((start, end), ...) as ISO dates."""
    out = []
    if el is not None:
        for r in el.iterfind("t:DateRange", NS):
            a = (r.findtext("t:StartDate", "", NS) or "").strip()
            b = (r.findtext("t:EndDate", "", NS) or "").strip() or a
            if a:
                out.append((a, b))
    return tuple(sorted(out))


def _profile(el):
    """An OperatingProfile -> (weekdays, holidays it runs on, holidays it doesn't, dates it also runs, dates it
    doesn't run), or None. TfL marks a closure (a weekend of planned work, say) in the usual timetable as dates it
    doesn't run."""
    if el is None:
        return None
    wd = set()
    dow = el.find("t:RegularDayType/t:DaysOfWeek", NS)
    if dow is not None:
        for c in dow:
            tag = c.tag.split("}")[1]
            if tag in DAYS:
                wd.add(DAYS.index(tag))
            elif tag in DAY_GROUPS:
                wd |= set(DAY_GROUPS[tag])
    on = el.find("t:BankHolidayOperation/t:DaysOfOperation", NS)
    off = el.find("t:BankHolidayOperation/t:DaysOfNonOperation", NS)
    names = lambda e: tuple(sorted(c.tag.split("}")[1] for c in e)) if e is not None else ()
    return (tuple(sorted(wd)), names(on), names(off),
            _ranges(el.find("t:SpecialDaysOperation/t:DaysOfOperation", NS)),
            _ranges(el.find("t:SpecialDaysOperation/t:DaysOfNonOperation", NS)))


def station_of(stop_ref):
    """'9400ZZLUBST1' (a platform) -> '940GZZLUBST' (the station the live data names). Heathrow T4 is 'HR41' -> 'HR4'."""
    s = "940G" + stop_ref[4:]
    return s[:-1] if re.fullmatch(r"940GZZLU[A-Z0-9]{3}\d", s) else s


def parse_txc(xml_bytes):
    """One TransXChange file -> {line, start, end, journeys: [(code, direction, profile, [(secs, stop, activity)])]}."""
    root = ET.fromstring(xml_bytes)
    svc = root.find("t:Services/t:Service", NS)
    code = (svc.findtext("t:ServiceCode", "", NS) or "").split("-")
    line = BY_CODE.get(code[1] if len(code) > 1 else "")
    if not line:
        return None
    start = datetime.date.fromisoformat(svc.findtext("t:OperatingPeriod/t:StartDate", "", NS))
    end_s = svc.findtext("t:OperatingPeriod/t:EndDate", "", NS)
    end = datetime.date.fromisoformat(end_s) if end_s else start + datetime.timedelta(days=90)
    svc_prof = _profile(svc.find("t:OperatingProfile", NS))
    sections = {}
    for sec in root.iterfind("t:JourneyPatternSections/t:JourneyPatternSection", NS):
        links = []
        for ln in sec.iterfind("t:JourneyPatternTimingLink", NS):
            f, t = ln.find("t:From", NS), ln.find("t:To", NS)
            links.append((f.findtext("t:StopPointRef", "", NS), f.findtext("t:Activity", "pickUpAndSetDown", NS), _dur(f.findtext("t:WaitTime", "", NS)),
                          t.findtext("t:StopPointRef", "", NS), t.findtext("t:Activity", "pickUpAndSetDown", NS), _dur(t.findtext("t:WaitTime", "", NS)),
                          _dur(ln.findtext("t:RunTime", "", NS))))
        sections[sec.get("id")] = links
    patterns = {}
    for jp in svc.iterfind("t:StandardService/t:JourneyPattern", NS):
        links = [l for r in jp.iterfind("t:JourneyPatternSectionRefs", NS) for l in sections.get(r.text, [])]
        patterns[jp.get("id")] = (jp.findtext("t:Direction", "outbound", NS), links)
    journeys = []
    for vj in root.iterfind("t:VehicleJourneys/t:VehicleJourney", NS):
        d, links = patterns.get(vj.findtext("t:JourneyPatternRef", "", NS), (None, None))
        if not links:
            continue
        h, m, s = (int(x) for x in vj.findtext("t:DepartureTime", "00:00:00", NS).split(":"))
        t = h * 3600 + m * 60 + s + 86400 * int(vj.findtext("t:DepartureDayShift", "0", NS) or 0)
        stops = []
        for i, (fs, fa, fw, ts, ta, tw, run) in enumerate(links):
            if i == 0:
                stops.append((t, fs, fa))
                t += fw
            t += run
            stops.append((t, ts, ta))
            t += tw
        journeys.append((vj.findtext("t:VehicleJourneyCode", "", NS), d, _profile(vj.find("t:OperatingProfile", NS)) or svc_prof, stops))
    return {"line": line, "start": start, "end": end, "journeys": journeys}


def _runs(prof, day, holidays):
    wd, on, off = prof[:3]
    iso = day.isoformat()
    if any(a <= iso <= b for a, b in (prof[4] if len(prof) > 4 else ())):
        return False
    if any(a <= iso <= b for a, b in (prof[3] if len(prof) > 3 else ())):
        return True
    if day in holidays["on"].get(on, set()):
        return True
    return day.weekday() in wd and day not in holidays["off"].get(off, set())


def to_gtfs(files, stations, path):
    """TransXChange files (parsed) + station names and positions -> a GTFS zip at path.
    Some lines have more than one timetable for the same date (a usual one and one for a weekend of planned work):
    on each date, the timetable covering the shortest stretch of dates wins, as the most specific one."""
    years = {y for f in files for y in range(f["start"].year, f["end"].year + 1)}
    holidays = {"on": {}, "off": {}}
    for f in files:
        for _, _, prof, _ in f["journeys"]:
            for which, names in (("on", prof[1]), ("off", prof[2])):
                holidays[which].setdefault(names, _holiday_dates(names, years))
    # which file each line uses on each date. A short timetable (two weeks or less) is TfL's timetable for a stretch of
    # planned work: it covers every date in it, so a date it has no trains on is a date the line is closed (the
    # Piccadilly line on 31 October and 1 November 2026), not a date for the usual timetable
    chosen = {}
    for f in files:
        span = (f["end"] - f["start"]).days
        d = f["start"]
        while d <= f["end"]:
            if span <= 14 or any(_runs(p, d, holidays) for _, _, p, _ in f["journeys"]):
                k = (f["line"], d)
                if k not in chosen or (span, -f["start"].toordinal()) < chosen[k][0]:
                    chosen[k] = ((span, -f["start"].toordinal()), id(f))
            d += datetime.timedelta(days=1)
    buf = io.BytesIO()
    used_stops = {}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        trips, stimes, cal = io.StringIO(), io.StringIO(), io.StringIO()
        tw, sw, cw = csv.writer(trips, lineterminator="\n"), csv.writer(stimes, lineterminator="\n"), csv.writer(cal, lineterminator="\n")
        tw.writerow(["route_id", "service_id", "trip_id", "direction_id", "trip_headsign"])
        sw.writerow(["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence", "pickup_type", "drop_off_type"])
        cw.writerow(["service_id", "date", "exception_type"])
        hhmmss = lambda t: f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"
        services = {}
        for f in files:
            dates = sorted(d for (line, d), (_, fid) in chosen.items() if fid == id(f))
            if not dates:
                continue
            fkey = hashlib.md5(f"{f['line']}{f['start']}{f['end']}{len(f['journeys'])}".encode()).hexdigest()[:8]
            for code, direction, prof, stops in f["journeys"]:
                sid = f"{fkey}-{hashlib.md5(repr(prof).encode()).hexdigest()[:8]}"
                if sid not in services:
                    services[sid] = [d for d in dates if _runs(prof, d, holidays)]
                    for d in services[sid]:
                        cw.writerow([sid, d.strftime("%Y%m%d"), 1])
                if not services[sid]:
                    continue
                tid = f"{fkey}-{code}"
                last = station_of(stops[-1][1])
                tw.writerow([f["line"], sid, tid, 1 if direction == "inbound" else 0, stations.get(last, {}).get("name", last)])
                for i, (t, stop, act) in enumerate(stops):
                    used_stops[stop] = station_of(stop)
                    p = 1 if act in ("setDown", "pass") else 0
                    dd = 1 if act in ("pickUp", "pass") else 0
                    sw.writerow([tid, hhmmss(t), hhmmss(t), stop, i + 1, p, dd])
        z.writestr("agency.txt", "agency_id,agency_name,agency_url,agency_timezone\nTfL,Transport for London,https://tfl.gov.uk,Europe/London\n")
        z.writestr("routes.txt", "route_id,route_short_name,route_long_name,route_type\n" +
                   "".join(f'{L["id"]},{L["name"]},"{L["title"]}",1\n' for L in LINES))
        st = io.StringIO()
        w = csv.writer(st, lineterminator="\n")
        w.writerow(["stop_id", "stop_name", "stop_lat", "stop_lon", "location_type", "parent_station"])
        for sid in sorted(set(used_stops.values())):
            s = stations.get(sid, {})
            w.writerow([sid, s.get("name", sid), s.get("lat", ""), s.get("lon", ""), 1, ""])
        for p, sid in sorted(used_stops.items()):
            s = stations.get(sid, {})
            w.writerow([p, s.get("name", sid), s.get("lat", ""), s.get("lon", ""), 0, sid])
        z.writestr("stops.txt", st.getvalue())
        z.writestr("trips.txt", trips.getvalue())
        z.writestr("stop_times.txt", stimes.getvalue())
        z.writestr("calendar_dates.txt", cal.getvalue())
    tmp = path + ".part"
    open(tmp, "wb").write(buf.getvalue())
    os.replace(tmp, path)


def stations_from(stoppoints):
    """The Unified API's Tube stations -> {station id: {name, lat, lon}}."""
    out = {}
    for p in stoppoints.get("stopPoints", stoppoints if isinstance(stoppoints, list) else []):
        nid = p.get("naptanId", "")
        if nid.startswith("940G"):
            out[nid] = {"name": re.sub(r" (Underground|DLR)? ?Station$", "", p.get("commonName", nid)).strip(),
                        "lat": round(p["lat"], 5) if p.get("lat") else "", "lon": round(p["lon"], 5) if p.get("lon") else ""}
    return out


def convert(lu_zip_bytes, stoppoints, path):
    z = zipfile.ZipFile(io.BytesIO(lu_zip_bytes))
    files = []
    for n in sorted(z.namelist()):
        if re.match(r"tfl_1-[A-Z]{3}-", os.path.basename(n)) and n.endswith(".xml"):
            f = parse_txc(z.read(n))
            if f and f["journeys"]:
                files.append(f)
    to_gtfs(files, stations_from(stoppoints), path)


def download_schedule(cfg, path):
    """TfL's weekly Journey Planner timetables: buses, the Tube, DLR and more in one zip. Only the Tube is kept."""
    outer = zipfile.ZipFile(io.BytesIO(_get(cfg, "journey-planner-timetables.zip", timeout=600)))
    inner = next(n for n in outer.namelist() if n.upper().startswith("LULDLR"))
    lu = outer.read(inner)
    # TfL's own files, kept for three weeks, so a fix to the way they're read can be checked against past days
    keep = os.path.join(os.path.dirname(path), "txc")
    os.makedirs(keep, exist_ok=True)
    open(os.path.join(keep, f"{datetime.date.today().isoformat()}.zip"), "wb").write(lu)
    for old in sorted(f for f in os.listdir(keep) if f.endswith(".zip"))[:-21]:
        os.remove(os.path.join(keep, old))
    convert(lu, json.loads(_get(cfg, "StopPoint/Mode/tube", timeout=120)), path)


# ---------------------------------------------------------------- live trains
def _norm(s):
    return re.sub(r"[^a-z]", "", (s or "").lower().replace("underground station", "").replace("station", ""))


def _secs(a):
    try:
        ea = datetime.datetime.fromisoformat(a["expectedArrival"][:19])
        ts = datetime.datetime.fromisoformat(a["timestamp"][:19])
        return (ea - ts).total_seconds()
    except (KeyError, ValueError):
        return 1e9


def _epoch(s):
    try:
        return datetime.datetime.fromisoformat(s[:19]).replace(tzinfo=datetime.timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _by_location(xs):
    """Split predictions that may belong to several trains by each train's own description of where it is. The one
    prediction for the station a train is standing at says only 'At Platform': it joins the group whose description
    names that station."""
    g, at = collections.defaultdict(list), []
    for a in xs:
        loc = (a.get("currentLocation") or "").strip()
        (at.append(a) if loc == "At Platform" else g[_norm(loc)].append(a))
    for a in at:
        nm = _norm(a.get("stationName"))[:8]
        named = [k for k in g if nm and nm in k]
        g[named[0] if named else "at" + nm].append(a)
    return list(g.values())


def _split(xs, order):
    """Predictions from several trains with one number -> one list per train. Each train is predicted at the stations
    ahead of it, so a train's next station is one that no other prediction in the group comes before on the line.
    Without the line's station order, split by each train's description of where it is."""
    if not order:
        return _by_location(xs)
    newest = max((_epoch(a.get("timestamp")) or 0) for a in xs)
    xs = [a for a in xs if (_epoch(a.get("expectedArrival")) or 0) >= newest - 15] or xs
    stations = {a["naptanId"] for a in xs}
    heads = [st for st in stations if not any((o, st) in order for o in stations if o != st)]
    if not heads:
        return _by_location(xs)
    return [[a for a in xs if a["naptanId"] == h] for h in heads]


def group_trains(arr, order=None):
    """Predictions -> trains: [{line, vid, next, dest, dir}].
    A train is its line, number and destination. Where that isn't enough (Metropolitan trains numbered '000', or two
    trains with the same number and destination), predictions are split by the train's description of where it is.
    Each station's predictions are refreshed separately, so a train's next station is its soonest prediction that
    isn't older than its newest one."""
    on_line = {line: {st for pair in o for st in pair} for line, o in (order or {}).items() if o}
    g = collections.defaultdict(list)
    for a in arr:
        line = a.get("lineId")
        # TfL sometimes files another line's train under a line it shares track with: keep only this line's stations
        if line in LINE_IDS and (line not in on_line or a.get("naptanId") in on_line[line]):
            g[(line, a.get("vehicleId") or "")].append(a)
    groups = []
    for (line, vid), xs in g.items():
        by_dest = collections.defaultdict(list)
        for a in xs:
            by_dest[a.get("destinationNaptanId") or ""].append(a)
        if "" in by_dest and len(by_dest) == 2:          # a prediction without a destination joins the only other one
            undest = by_dest.pop("")
            next(iter(by_dest.values())).extend(undest)
        for dest, ys in by_dest.items():
            # the same station predicted twice, minutes apart, means two trains (twice within a minute or two is one
            # train predicted at two platforms)
            when = collections.defaultdict(list)
            for a in ys:
                if a["naptanId"] != dest:
                    when[a["naptanId"]].append(_epoch(a.get("expectedArrival")) or 0)
            two = any(max(v) - min(v) > 180 for v in when.values())
            if not vid.strip("0") or not dest or two:
                groups += [(line, vid, z) for z in _split(ys, (order or {}).get(line))]
            else:
                groups.append((line, vid, ys))
    out = []
    for line, vid, xs in groups:
        newest = max((_epoch(a.get("timestamp")) or 0) for a in xs)
        live = [a for a in xs if (_epoch(a.get("expectedArrival")) or 0) >= newest - 15] or xs
        live.sort(key=lambda a: _epoch(a.get("expectedArrival")) or 0)
        dest = collections.Counter(a["destinationNaptanId"] for a in xs if a.get("destinationNaptanId")).most_common(1)
        d = collections.Counter(a["direction"] for a in xs if a.get("direction")).most_common(1)
        out.append({"line": line, "vid": vid, "next": live[0]["naptanId"], "dest": dest[0][0] if dest else "",
                    "dir": d[0][0] if d else ""})
    return out


_PREV = {}            # (line, number) -> [(run id, next station, time)] from the last poll, for trains that share a number
_SEQ = {"t": 0, "order": {}}


def _order(cfg):
    """For each line, every pair of stations a train can pass in order within 4 stops: (a, b) -> stops between."""
    if time.time() - _SEQ["t"] < 86400 and _SEQ["order"]:
        return _SEQ["order"]
    order = {}
    for L in LINES:
        o = {}
        for d in ("inbound", "outbound"):
            try:
                seq = json.loads(_get(cfg, f"Line/{L['id']}/Route/Sequence/{d}"))
            except Exception:
                continue
            for r in seq.get("orderedLineRoutes", []):
                ids = r.get("naptanIds", [])
                for i, a in enumerate(ids):
                    for k in range(1, 5):
                        if i + k < len(ids):
                            o[(a, ids[i + k])] = min(k, o.get((a, ids[i + k]), 9))
        order[L["id"]] = o
    _SEQ.update(t=time.time(), order=order)
    return order


def assign_runs(trains, order, now, prev=None):
    """A stable run id for every train. A number used by one train is its run id. Trains that share a number keep the id
    of the train of that number they're closest behind on the line since the last poll; a new one gets a new id."""
    prev = _PREV if prev is None else prev
    by = collections.defaultdict(list)
    for t in trains:
        by[(t["line"], t["vid"])].append(t)
    nxt = {}
    for (line, vid), ts in by.items():
        if len(ts) == 1 and vid.strip("0") and not any("#" in r for r, _, _ in prev.get((line, vid), [])):
            ts[0]["rn"] = vid
            nxt[(line, vid)] = [(vid, ts[0]["next"], now)]
            continue
        old = [p for p in prev.get((line, vid), []) if now - p[2] < 600]
        o = order.get(line, {})
        pairs = []
        for i, t in enumerate(ts):
            for j, (rn, st, _) in enumerate(old):
                cost = 0 if st == t["next"] else o.get((st, t["next"]))
                if cost is not None:
                    pairs.append((cost, i, j))
        taken_t, taken_o = set(), set()
        for cost, i, j in sorted(pairs):
            if i not in taken_t and j not in taken_o:
                ts[i]["rn"] = old[j][0]
                taken_t.add(i); taken_o.add(j)
        used = {t.get("rn") for t in ts}
        k = 0
        for t in ts:
            if not t.get("rn"):
                while f"{vid}#{now // 60 % 10000}{k}" in used:
                    k += 1
                t["rn"] = f"{vid}#{now // 60 % 10000}{k}"
                used.add(t["rn"])
        nxt[(line, vid)] = [(t["rn"], t["next"], now) for t in ts]
    prev.clear()
    prev.update(nxt)
    return trains


def fetch(cfg):
    """Every Tube train, as [line, run, direction, next station, destination, 0, None]."""
    arr = json.loads(_get(cfg, "Mode/tube/Arrivals?count=-1", timeout=60))
    try:
        order = _order(cfg)
    except Exception:
        order = {}
    trains = assign_runs(group_trains(arr, order), order, int(time.time()))
    return [[t["line"], t["rn"], t["dir"], t["next"], t["dest"], 0, None] for t in trains]


# ---------------------------------------------------------------- line status
DISRUPTIVE = ("delay", "suspend", "closure", "closed", "reduced service", "severe", "part suspended", "minor delays", "special service")


def fetch_alerts(cfg):
    """Current line status as alerts. Planned closures count as planned work, not disruptions."""
    out = []
    for L in json.loads(_get(cfg, "Line/Mode/tube/Status")):
        line = L.get("id")
        if line not in LINE_IDS:
            continue
        for s in L.get("lineStatuses", []):
            sev = s.get("statusSeverityDescription") or ""
            if sev.lower() in ("good service", "information", "no issues", "service closed"):
                continue
            reason = (s.get("reason") or "").strip()
            cat = ((s.get("disruption") or {}).get("category") or "").lower()
            planned = cat == "plannedwork" or "planned" in sev.lower()
            out.append({"id": hashlib.md5(f"{line}|{sev}|{reason}".encode()).hexdigest()[:12],
                        "headline": reason or f"{L.get('name')}: {sev}", "impact": sev, "lines": [line],
                        "significant": not planned and any(k in sev.lower() for k in DISRUPTIVE),
                        "work": planned})
    return out


CIRCLE_WINDOW = 90 * 60     # a Circle train seen as Circle this close in time, with the same number, is the same train
CIRCLE_ONLY_END = "940GZZLUERC"     # Edgware Road (Circle line): Circle trains end there, Hammersmith & City trains never do


def _num(rn):
    return (rn or "").split("#")[0]


def fix_tracks(tracks, sched=None):
    """Where the Circle and Hammersmith & City lines share track (Hammersmith to Edgware Road, and Baker Street to
    Liverpool Street), TfL's live data often files a Circle train under the Hammersmith & City line. Those sightings go
    back to the Circle line: a train heading for Edgware Road (Circle line), where Hammersmith & City trains never end,
    and a train with the number of a Circle train seen in the 90 minutes before or after, whichever way it's heading,
    when no Circle train of that number is seen at that moment (which would make them two trains). A Circle train runs
    from Hammersmith round the loop to Edgware Road and back within that time, and TfL's live data often files one
    direction of it as Hammersmith & City (at Baker Street on November 24, 2026, every Circle train heading for
    Hammersmith). Circle and Hammersmith & City trains don't share numbers.
    On a day of planned work when TfL's timetable has Circle trains but no Hammersmith & City trains (November 28,
    2026), every train the live data files as Hammersmith & City goes to the Circle line: there's no Hammersmith & City
    timetable for it to be checked against."""
    if sched is not None and "circle" in sched and "hammersmith-city" not in sched and tracks.get("hammersmith-city"):
        cir = tracks["circle"]
        moved = 0
        for (rn, trip), pts in tracks.pop("hammersmith-city").items():
            cir[(f"hc{rn}", trip)].extend(pts)
            cir[(f"hc{rn}", trip)].sort()
            moved += len(pts)
        return moved
    hc, cir = tracks.get("hammersmith-city"), tracks.get("circle")
    if not hc or cir is None:
        return 0
    seen = collections.defaultdict(list)            # Circle train number -> [(sec, destination, run)]
    for (rn, trip), pts in cir.items():
        for p in pts:
            seen[_num(rn)].append((p[0], p[3], rn))
    for v in seen.values():
        v.sort()
    import bisect
    moved = 0
    for key in list(hc):
        rn, trip = key
        n = _num(rn)
        keep, go = [], collections.defaultdict(list)
        for p in hc[key]:
            sec, dest = p[0], p[3]
            target = None
            near = seen.get(n, [])
            if near:
                i = bisect.bisect_left(near, (sec - CIRCLE_WINDOW,))
                win = near[i:bisect.bisect_right(near, (sec + CIRCLE_WINDOW, "\uffff"))]
                same_time = any(abs(x[0] - sec) < 30 for x in win)
                if win and not same_time:
                    target = min(win, key=lambda x: abs(x[0] - sec))[2]
            if target is None and dest == CIRCLE_ONLY_END:
                target = f"hc{rn}"
            if target is None:
                keep.append(p)
            else:
                go[(target, trip)].append(p)
        for k2, pts in go.items():
            cir.setdefault(k2, []).extend(pts)
            cir[k2].sort()
            moved += len(pts)
        if keep:
            hc[key] = keep
        else:
            del hc[key]
    return moved


def trip_key(static_trip_id):
    return None                     # the live data has no timetable trip ids
