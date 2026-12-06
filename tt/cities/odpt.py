"""Shared reader for railways published through the Public Transportation Open Data Center (ODPT): live train
positions (odpt:Train), every train's timetable (odpt:TrainTimetable), stations (odpt:Station), special calendars
(odpt:Calendar) and service status (odpt:TrainInformation). Used by Tokyo (Toei) and Yokohama.

ODPT does not publish these lines as GTFS, so this reads ODPT's own timetable format. The upside: the live feed and
the timetable share train numbers, so each live train is matched to its own timetable.

Each function takes the city module (m), which supplies CITY, LINES, BY_RAILWAY and OPERATORS.
Needs: pip install holidays   (Japan's public holiday calendar, which decides weekday vs holiday timetables)
"""
import json
import os
import urllib.parse
import urllib.request
import zipfile

API = "https://api.odpt.org/api/v4/"
API_PUBLIC = "https://api-public.odpt.org/api/v4/"       # some operators' data is also served here without a key
NORMAL = ("平常", "Normal")


def short(v, kind):
    """'odpt.Station:TokyoMetro.Ginza.Shibuya' -> 'TokyoMetro.Ginza.Shibuya'."""
    if isinstance(v, list):
        v = v[0] if v else None
    if not v:
        return None
    return v.split(":", 1)[1] if v.startswith(f"odpt.{kind}:") else v


def configured(cfg):
    key = cfg.get("consumer_key") or ""
    return bool(key) and not key.startswith("PASTE")


def get(cfg, kind, params, timeout=30):
    """One ODPT query. Tries the keyed API first, then the public one."""
    errors = []
    for base, keyed in ((cfg.get("api_url", API), True), (cfg.get("public_api_url", API_PUBLIC), False)):
        q = dict(params)
        if keyed:
            q["acl:consumerKey"] = cfg.get("consumer_key", "")
        url = f"{base}{kind}?{urllib.parse.urlencode(q)}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "timetable-test (neon-avocado.com/transit)"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            errors.append(f"{base}: {e}")
    raise RuntimeError(" | ".join(errors)[:300])


def direction(railway, rail_direction):
    """Directions are kept per railway, so a branch never mixes with the main line."""
    return f"{railway}>{short(rail_direction, 'RailDirection') or '?'}"


def fetch(m, cfg):
    """Every train in service, as [line, train number, direction, next station, destination, delayed 5+ min 0/1, trip id]."""
    out, errors = [], []
    for op in cfg.get("operators", m.OPERATORS):
        try:
            data = get(cfg, "odpt:Train", {"odpt:operator": f"odpt.Operator:{op}"})
        except Exception as e:
            errors.append(f"{op}: {e}")
            continue
        for t in data:
            rw = short(t.get("odpt:railway"), "Railway")
            line = m.BY_RAILWAY.get(rw)
            num = t.get("odpt:trainNumber")
            frm, to = short(t.get("odpt:fromStation"), "Station"), short(t.get("odpt:toStation"), "Station")
            nxt = to or frm                     # stopped at a station: that station; between two: the one ahead
            if not (line and num and nxt):
                continue
            delay = t.get("odpt:delay") or 0
            out.append([line, num, direction(rw, t.get("odpt:railDirection")), nxt,
                        short(t.get("odpt:destinationStation"), "Station") or "", 1 if delay >= 300 else 0, f"{rw}:{num}"])
    if errors and not out:
        raise RuntimeError(" | ".join(errors)[:300])
    return out


def fetch_alerts(m, cfg):
    out = []
    for op in cfg.get("operators", m.OPERATORS):
        for a in get(cfg, "odpt:TrainInformation", {"odpt:operator": f"odpt.Operator:{op}"}):
            rw = short(a.get("odpt:railway"), "Railway")
            line = m.BY_RAILWAY.get(rw)
            status = a.get("odpt:trainInformationStatus") or {}
            text = a.get("odpt:trainInformationText") or {}
            st_ja, st_en = status.get("ja", ""), status.get("en", "")
            significant = bool(line) and bool(st_ja or st_en) and not any(n in (st_ja + st_en) for n in NORMAL)
            out.append({"id": f"{rw}:{a.get('odpt:timeOfOrigin') or a.get('dc:date')}", "headline": text.get("en") or text.get("ja") or "",
                        "impact": st_en or st_ja, "lines": [line] if line else [], "significant": significant,
                        "headline_ja": text.get("ja") or "", "impact_ja": st_ja})
    return out


CAP = 1000             # ODPT answers a question with at most this many items, and silently drops the rest
READER = 2             # bump when the way timetables are downloaded changes, so the next nightly downloads them again
STANDARD_CALENDARS = ("Weekday", "Saturday", "Holiday", "SaturdayHoliday", "Sunday", "SundayHoliday")


def _key(t):
    return t.get("owl:sameAs") or f"{t.get('odpt:trainNumber')}|{t.get('odpt:calendar')}|{t.get('odpt:railDirection')}"


def _timetables(m, cfg, rw, calendars):
    """Every timetable on one railway. A busy railway (Toei Asakusa) has more than ODPT will return at once, so when the
    answer comes back full, ask again direction by direction, and if that's still full, calendar by calendar."""
    base = {"odpt:railway": f"odpt.Railway:{rw}"}
    data = get(cfg, "odpt:TrainTimetable", base, timeout=300)
    if len(data) < CAP:
        return data, False
    found = {_key(t): t for t in data}
    dirs = {t.get("odpt:railDirection") for t in data if t.get("odpt:railDirection")}
    try:
        for r in get(cfg, "odpt:Railway", {"owl:sameAs": f"odpt.Railway:{rw}"}, timeout=60):
            dirs |= {r.get(k) for k in ("odpt:ascendingRailDirection", "odpt:descendingRailDirection") if r.get(k)}
    except Exception:
        pass
    cals = {t.get("odpt:calendar") for t in data if t.get("odpt:calendar")} | calendars
    still_full = False
    for d in sorted(dirs):
        part = get(cfg, "odpt:TrainTimetable", {**base, "odpt:railDirection": d}, timeout=300)
        if len(part) < CAP:
            found.update((_key(t), t) for t in part)
            continue
        for c in sorted(cals):
            sub = get(cfg, "odpt:TrainTimetable", {**base, "odpt:railDirection": d, "odpt:calendar": c}, timeout=300)
            still_full = still_full or len(sub) >= CAP
            found.update((_key(t), t) for t in sub)
    print(f"{m.CITY['id']}: {rw} has more than {CAP} timetables, downloaded {len(found)} in parts", flush=True)
    return list(found.values()), still_full


def download_schedule(m, cfg, path):
    """Timetables (one query per railway, split further when a railway has too many), stations and special calendars,
    into one zip, with a note of how it was downloaded (meta.json)."""
    files = {"calendars.json": get(cfg, "odpt:Calendar", {}, timeout=120)}
    ops = tuple(f"{op}." for op in m.OPERATORS)
    calendars = {f"odpt.Calendar:{c}" for c in STANDARD_CALENDARS}
    for c in files["calendars.json"]:
        cid = short(c.get("owl:sameAs"), "Calendar") or ""
        if cid.startswith("Specific.") and any(o in cid for o in ops):
            calendars.add(f"odpt.Calendar:{cid}")
    incomplete = []
    for L in m.LINES:
        for rw in L["railways"]:
            data, full = _timetables(m, cfg, rw, calendars)
            if full:
                incomplete.append(rw)
                print(f"{m.CITY['id']}: {rw} still has more than {CAP} timetables for one direction and calendar, so some may be missing", flush=True)
            if not data:
                print(f"{m.CITY['id']}: {rw} returned no timetables", flush=True)
            files[f"timetable-{rw}.json"] = data
    for op in m.OPERATORS:
        files[f"stations-{op}.json"] = get(cfg, "odpt:Station", {"odpt:operator": f"odpt.Operator:{op}"}, timeout=120)
    files["meta.json"] = {"reader": READER, "incomplete": incomplete}
    tmp = path + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, json.dumps(data, ensure_ascii=False))
    os.replace(tmp, path)
    return path


def schedule_outdated(path):
    """True when a downloaded timetable was made by an older version of this reader (so it may be missing trains)."""
    try:
        with zipfile.ZipFile(path) as z:
            return json.loads(z.read("meta.json")).get("reader", 0) < READER
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return True


def calendars_for(date):
    """ODPT calendar names that apply on this date (before special calendars)."""
    try:
        import holidays
        hol = date in holidays.Japan(years=[date.year])
    except ImportError:
        hol = False
    if (date.month == 12 and date.day >= 30) or (date.month == 1 and date.day <= 3):
        hol = True                                  # the New Year holidays run on the holiday timetable
    day = date.strftime("%A")
    if hol or date.weekday() == 6:
        return {"Holiday", "SaturdayHoliday", "Sunday", "SundayHoliday", day}
    if date.weekday() == 5:
        return {"Saturday", "SaturdayHoliday", day}
    return {"Weekday", day}


def secs(hhmm, day0):
    h, m = (int(x) for x in hhmm.split(":")[:2])
    s = h * 3600 + m * 60
    return s + 86400 if s < day0 else s       # ODPT writes 00:15 for a quarter past midnight


def stations_ja(src):
    """Station id -> Japanese name, from the stations in a downloaded timetable zip."""
    out = {}
    try:
        with zipfile.ZipFile(src) as z:
            for n in z.namelist():
                if n.startswith("stations-"):
                    for s in json.loads(z.read(n).decode("utf-8")):
                        sid, ja = short(s.get("owl:sameAs"), "Station"), (s.get("odpt:stationTitle") or {}).get("ja") or s.get("dc:title")
                        if sid and ja:
                            out[sid] = ja
    except (OSError, zipfile.BadZipFile):
        pass
    return out


def load_schedule(m, src, date, assemble, bundled=None):
    """bundled: {railway: {"stations": [[id, en, ja, lat, lon], ...]}}, names and positions to start from (Tokyo)."""
    z = zipfile.ZipFile(src)
    load = lambda n: json.loads(z.read(n).decode("utf-8"))
    names, coords = {}, {}
    for rw in (bundled or {}).values():
        for sid, en, ja, lat, lon in rw["stations"]:
            names[sid] = en
            coords.setdefault(sid, [lat, lon])
    for n in z.namelist():
        if n.startswith("stations-"):
            for s in load(n):
                sid = short(s.get("owl:sameAs"), "Station")
                title = (s.get("odpt:stationTitle") or {}).get("en") or s.get("dc:title")
                if sid and title:
                    names[sid] = title
                if sid and s.get("geo:lat") is not None:
                    coords[sid] = [round(float(s["geo:lat"]), 5), round(float(s["geo:long"]), 5)]
    specific = {}
    if "calendars.json" in z.namelist():
        for c in load("calendars.json"):
            cid = short(c.get("owl:sameAs"), "Calendar")
            if cid and c.get("odpt:day"):
                specific[cid] = set(c["odpt:day"])
    usual = calendars_for(date)
    iso = date.isoformat()
    day0 = m.CITY["service_day_start_h"] * 3600
    entries = []
    for n in z.namelist():
        if not n.startswith("timetable-"):
            continue
        trains = load(n)
        cal = lambda t: short(t.get("odpt:calendar"), "Calendar") or ""
        special_today = {c for c in {cal(t) for t in trains} if iso in specific.get(c, ())}
        for t in trains:
            c = cal(t)
            if special_today:
                if c not in special_today:
                    continue                    # a special calendar replaces the usual one for this railway today
            elif c not in usual:
                continue
            rw = short(t.get("odpt:railway"), "Railway")
            line = m.BY_RAILWAY.get(rw)
            if not line:
                continue
            rows, prev = [], None
            for o in t.get("odpt:trainTimetableObject", []):
                tm = o.get("odpt:departureTime") or o.get("odpt:arrivalTime")
                st = short(o.get("odpt:departureStation") or o.get("odpt:arrivalStation"), "Station")
                if not (tm and st):
                    continue
                s = secs(tm, day0)
                if prev is not None and s < prev - 6 * 3600:
                    s += 86400
                rows.append((s, st)); prev = s
            if len(rows) >= 2:
                entries.append((f"{rw}:{t.get('odpt:trainNumber')}", line, direction(rw, t.get("odpt:railDirection")), rows))
    return assemble(entries, names, m, date, coords)
