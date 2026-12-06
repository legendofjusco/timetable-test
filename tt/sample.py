"""SAMPLE DATA ONLY. For each city, builds a made-up schedule in the agency's own format and two weeks of
made-up live-feed snapshots, so scoring and the site can be tested and previewed before the real collector runs.
Real station ids and names, invented timetables and invented problems. Never mix with real data."""
import csv
import gzip
import io
import json
import math
import os
import random
import zipfile

from .collect import raw_path
from .score import _base

HERE = os.path.dirname(os.path.abspath(__file__))


def _hav(a, b):
    (la1, lo1), (la2, lo2) = a, b
    p = math.pi / 180
    h = math.sin((la2 - la1) * p / 2) ** 2 + math.cos(la1 * p) * math.cos(la2 * p) * math.sin((lo2 - lo1) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


# ---------------------------------------------------------------- Chicago
CHI_LOOP = {"40380", "40260", "41700", "40680", "40850", "40160", "40040", "40730"}


def chicago_profile():
    d = json.load(open(os.path.join(HERE, "data", "chicago_stations.json"), encoding="utf-8"))
    ids = {k: [[str(s) for s in seq] for seq in v] for k, v in d["ids"].items()}
    names = {str(k): v for k, v in d["names"].items()}
    pats = {}
    for line, seqs in ids.items():
        if line == "purple":
            pats[line] = [("shuttle", seqs[0][:9], False, False), ("express", seqs[0], True, True)]
        else:
            pats[line] = [(f"p{i}", s, False, False) for i, s in enumerate(seqs)]
    coords = {k: tuple(v) for k, v in json.load(open(os.path.join(HERE, "data", "chicago_coords_approx.json"), encoding="utf-8")).items()}
    return {
        "names": names, "coords": coords, "patterns": pats,
        "headway": {"red": (6, 7.5, 10, 15), "blue": (7, 8, 10, 15), "brown": (6, 8, 10, None), "green": (8, 10, 12, None),
                    "orange": (7, 10, 12, None), "pink": (10, 12, 15, None), "purple": (10, 12, 15, None), "yellow": (10, 12, 15, None)},
        "branch_split": {"green"},
        "ghost": {"red": (.04, .045), "blue": (.065, .06), "brown": (.015, .012), "green": (.06, .02), "orange": (.02, .045),
                  "pink": (.08, .075), "purple": (.02, .02), "yellow": (.05, .04)},
        "events": [(10, "blue", 7 * 3600 + 40 * 60, 45, 22, .5, "Blue Line trains are operating with delays due to a signal problem near Clark/Lake (sample)"),
                   (12, "red", 17 * 3600 + 25 * 60, 30, 18, .3, "Red Line trains are operating with delays due to a medical emergency at Belmont (sample)"),
                   (7, "pink", 11 * 3600, 120, 0, .45, "Pink Line trains are operating with delays due to a disabled train (sample)"),
                   (3, "orange", 8 * 3600, 25, 15, .2, "Orange Line trains are operating with delays due to police activity at Midway (sample)")],
        "outage_day": 5,
        "platform": lambda st, d: f"P{st}{d}",
        "dir_label": lambda line, d: ({"blue": ("5", "1"), "orange": ("5", "1")}.get(line, ("1", "5")))[d],
        "travel": lambda a, b: 60 if (a in CHI_LOOP and b in CHI_LOOP) else 108,
        "static_trip": lambda sid, route, d, t, pname, k: f"{route}-{sid}-{pname}-{d}-{k}",
        "rt_trip": lambda static: None,
        "run": lambda line, n, t, d: str(100 + n % 900),
        "flag_delays": True,
        "active": _gtfs_active, "trips": _gtfs_trips,
    }


# ---------------------------------------------------------------- New York
# Approximate stop patterns for the sample (the real collector reads them from the MTA's schedule).
NYC_ROUTES = {
    "1": ["101-139", "142"], "2": ["201-222", "120", "123", "127", "128", "132", "137", "228-239", "241-247"],
    "3": ["301", "302", "224-227", "120", "123", "127", "128", "132", "137", "228-239", "248-257"],
    "4": ["401-416", "621", "625", "626", "629", "631", "635", "640", "418", "419", "420", "423", "235", "239", "250"],
    "5": ["501-505", "213-222", "416", "621", "625", "626", "629", "631", "635", "640", "418", "419", "423", "235", "241-247"],
    "6": ["601-640"], "7": ["701-726"],
    "a": ["A02", "A03", "A05", "A06", "A07", "A09", "A12", "A15", "A24", "A27", "A28", "A31", "A32", "A34", "A36", "A38", "A40", "A41", "A42", "A46", "A48", "A51", "A55", "A57-A65"],
    "c": ["A09-A55"],
    "e": ["G05", "G06", "G07", "F05", "F06", "G08", "G14", "G21", "F09", "F11", "F12", "D14", "A25", "A27", "A28", "A30", "A31", "A32", "A33", "A34", "E01"],
    "b": ["D03-D13", "A14-A24", "D14-D17", "D20-D22", "D24", "D25", "D26", "D28", "D31", "D35", "D39", "D40"],
    "d": ["D01-D13", "A15", "A24", "D14-D17", "D20-D22", "R31", "R36", "B12-B23", "D43"],
    "f": ["F01-F07", "G08", "G14", "B04", "B06", "B08", "B10", "D15-D21", "F14-F16", "F18", "A41", "F20-F39", "D43"],
    "m": ["M01", "M04-M06", "M08-M14", "M16", "M18", "D21", "D20", "D19", "D18", "D17", "D16", "D15", "F12", "F11", "F09", "G21-G08"],
    "g": ["G22", "G24", "G26", "G28-G36", "A42", "F20-F27"],
    "j": ["G05", "G06", "J12-J31", "M11-M14", "M16", "M18-M23"],
    "z": ["G05", "G06", "J12", "J14", "J15", "J17", "J20", "J21", "J23", "J24", "J27", "J28", "J30", "J31", "M11", "M16", "M18-M23"],
    "l": ["L01-L29"],
    "n": ["R01", "R03", "R04", "R05", "R06", "R08", "R09", "R11", "R13", "R14", "R16", "R17", "R20", "Q01", "R31", "R36", "R41", "N02-N10", "D43"],
    "q": ["Q05", "Q04", "Q03", "B08", "R14", "R16", "R17", "R20", "Q01", "R30", "D24", "D25-D43"],
    "r": ["G08-G21", "R11", "R13-R45"],
    "w": ["R01", "R03", "R04", "R05", "R06", "R08", "R09", "R11", "R13-R27"],
    "s42": ["902", "901"], "srp": ["H04", "H12", "H13", "H14", "H15"],
}


def _expand(spec, have):
    out = []
    for part in spec:
        if "-" in part:
            a, b = part.split("-")
            pre = a.rstrip("0123456789")
            na, nb = int(a[len(pre):]), int(b[len(pre):])
            w = len(a) - len(pre)
            rng = range(na, nb + 1) if na <= nb else range(na, nb - 1, -1)
            out += [f"{pre}{n:0{w}d}" for n in rng if f"{pre}{n:0{w}d}" in have]
        elif part in have:
            out.append(part)
    return out


def newyork_profile():
    st = json.load(open(os.path.join(HERE, "data", "nyc_stations.json"), encoding="utf-8"))
    names = {k: v[0] for k, v in st.items()}
    coords = {k: (v[1], v[2]) for k, v in st.items()}
    pats = {}
    for line, spec in NYC_ROUTES.items():
        seq = _expand(spec, st)
        peak = line == "z"
        weekday = line in ("b", "w", "z", "m")
        pats[line] = [("01R", seq, peak, weekday)]
    route_of = {L["id"]: L["gtfs"][0] for L in __import__("tt.cities.newyork", fromlist=["LINES"]).LINES}

    def travel(a, b):
        km = _hav(coords[a], coords[b])
        return 25 + km / 34 * 3600

    return {
        "names": names, "coords": coords, "patterns": pats,
        "headway": {"1": (4, 6, 8, 20), "2": (5, 8, 10, 20), "3": (5, 8, 10, None), "4": (4, 6, 8, 20), "5": (5, 8, 10, None),
                    "6": (3, 5, 8, 20), "7": (3, 5, 8, 20), "a": (5, 8, 10, 20), "c": (8, 10, 12, None), "e": (4, 6, 8, 20),
                    "b": (8, 10, 12, None), "d": (5, 8, 10, 20), "f": (4, 7, 9, 20), "m": (8, 10, 12, None), "g": (8, 10, 12, 20),
                    "j": (6, 8, 10, 20), "z": (10, 10, 10, None), "l": (3, 5, 8, 20), "n": (6, 8, 10, 20), "q": (6, 8, 10, 20),
                    "r": (6, 8, 10, 20), "w": (8, 10, 12, None), "s42": (4, 5, 6, None), "srp": (15, 20, 20, None)},
        "branch_split": set(),
        "ghost": {"1": (.02, .02), "2": (.045, .04), "3": (.05, .05), "4": (.03, .035), "5": (.06, .055), "6": (.02, .025),
                  "7": (.015, .015), "a": (.07, .065), "c": (.065, .06), "e": (.03, .03), "b": (.05, .045), "d": (.045, .05),
                  "f": (.07, .03), "m": (.04, .04), "g": (.05, .045), "j": (.035, .035), "z": (.03, .03), "l": (.012, .012),
                  "n": (.05, .05), "q": (.03, .035), "r": (.055, .075), "w": (.04, .04), "s42": (.01, .01), "srp": (.04, .04)},
        "events": [(9, "a", 8 * 3600 + 10 * 60, 45, 20, .45, "Northbound A trains are delayed while crews address a signal problem (sample)"),
                   (11, "f", 17 * 3600 + 20 * 60, 40, 15, .35, "F trains are delayed after a train with mechanical problems (sample)"),
                   (12, "2", 7 * 3600 + 50 * 60, 30, 12, .3, "2 and 3 trains are running with delays (sample)"),
                   (12, "3", 7 * 3600 + 50 * 60, 30, 12, .3, "2 and 3 trains are running with delays (sample)"),
                   (8, "r", 13 * 3600, 90, 0, .4, "R trains are running less often (sample)")],
        "outage_day": 4,
        "platform": lambda s, d: f"{s}{'N' if d == 0 else 'S'}",
        "dir_label": lambda line, d: "N" if d == 0 else "S",
        "travel": travel,
        "static_trip": lambda sid, route, d, t, pname, k: f"SAMPLE-{sid}_{round(t / 60 * 100):06d}_{route}..{'N' if d == 0 else 'S'}{pname}",
        "rt_trip": lambda static: static.split("_", 1)[1],
        "run": lambda line, n, t, d: f"{route_of[line]} {int(t // 3600) % 24:02d}{int(t % 3600 // 60):02d}+",
        "flag_delays": False,
        "reverse_listed": True,           # routes above are listed southbound (direction 1)
        "active": _gtfs_active, "trips": _gtfs_trips,
    }


# ---------------------------------------------------------------- Tokyo
TOKYO_EXPRESS = {
    "TokyoMetro.Tozai": ("rapid", {"MinamiSunamachi", "NishiKasai", "Kasai", "MinamiGyotoku", "Gyotoku"}),
    "TokyoMetro.Fukutoshin": ("express", {"ChikatetsuNarimasu", "ChikatetsuAkatsuka", "Heiwadai", "Hikawadai", "Senkawa", "Kanamecho",
                                          "Zoshigaya", "NishiWaseda", "HigashiShinjuku", "KitaSando"}),
}


def tokyo_profile():
    from .cities import tokyo
    st = json.load(open(os.path.join(HERE, "data", "tokyo_stations.json"), encoding="utf-8"))
    names, coords, pats = {}, {}, {}
    for rw, R in st.items():
        for sid, en, ja, lat, lon in R["stations"]:
            names[sid] = en; coords[sid] = (lat, lon)
        seq = [x[0].replace("Toei.Oedo.Tochomae.1", "Toei.Oedo.Tochomae") for x in R["stations"]]   # the loop passes Tochomae twice
        if rw == "TokyoMetro.Chiyoda":
            seq = seq[:-1]                     # the Ayase - Kita-Ayase shuttle is left out of the sample
        pats[rw] = seq

    def travel(a, b):
        return 30 + _hav(coords[a], coords[b]) / 36 * 3600

    hw = {"ginza": (2.5, 3.5, 5), "marunouchi": (2, 4, 5), "hibiya": (2.5, 5, 6), "tozai": (2.5, 5, 6), "chiyoda": (2.5, 5, 6),
          "yurakucho": (3, 6, 7), "hanzomon": (2.5, 5, 6), "namboku": (4, 6, 8), "fukutoshin": (3, 6, 7), "asakusa": (3, 6, 8),
          "mita": (3, 6, 8), "shinjuku": (3, 6, 8), "oedo": (2.5, 4, 6)}
    return {
        "names": names, "coords": coords, "railways": pats, "travel": travel,
        "headway": {k: (*v, None) for k, v in hw.items()}, "branch_headway": (6, 8, 10, None),
        "ghost": {L["id"]: (.002, .002) for L in tokyo.LINES} | {"tozai": (.006, .004), "oedo": (.004, .003)},
        "events": [(9, "tozai", 8 * 3600 + 5 * 60, 50, 9, .12, "東西線は、混雑の影響で遅れが出ています。(sample) The Tozai Line is delayed due to crowding."),
                   (11, "hanzomon", 17 * 3600 + 40 * 60, 35, 6, .08, "半蔵門線は、東急線内での車両点検の影響で遅れが出ています。(sample)"),
                   (6, "oedo", 13 * 3600, 25, 14, .3, "大江戸線は、人身事故の影響で一部列車に遅れが出ています。(sample)")],
        "outage_day": 3,
        "drift": (0.5, 5), "offset_sd": 20, "delay_flag_s": 300,
        "flag_delays": True,
        "active": tokyo.calendars_for, "trips": _odpt_trips,
    }


PROFILES = {"chicago": chicago_profile, "newyork": newyork_profile, "tokyo": tokyo_profile}


def _gtfs_active(date):
    return {"WK"} if date.weekday() < 5 else ({"SA"} if date.weekday() == 5 else {"SU"})


def _gtfs_trips(path, city, prof):
    """Every trip in a (sample) GTFS file: service, line, direction, stops."""
    z = zipfile.ZipFile(path)
    rd = lambda n: csv.DictReader(io.TextIOWrapper(z.open(n), encoding="utf-8"))
    by_route = {L["gtfs"][0]: L["id"] for L in city.LINES}
    parent = {r["stop_id"]: r["parent_station"] or r["stop_id"] for r in rd("stops.txt")}
    trips = {r["trip_id"]: r for r in rd("trips.txt")}
    stimes = {}
    for r in rd("stop_times.txt"):
        h, m, sec = map(int, r["arrival_time"].split(":"))
        stimes.setdefault(r["trip_id"], []).append((int(r["stop_sequence"]), h * 3600 + m * 60 + sec, parent[r["stop_id"]]))
    out = []
    for tid, st in stimes.items():
        st.sort()
        tr = trips[tid]
        line, d = by_route[tr["route_id"]], int(tr["direction_id"])
        out.append({"tid": tid, "service": tr["service_id"], "line": line, "d": d, "label": prof["dir_label"](line, d),
                    "run": None, "stops": [(t, s) for _, t, s in st], "rt": prof["rt_trip"](tid)})
    return out


def _odpt_trips(path, city, prof):
    """Every train in an ODPT timetable zip, read the same way the real reader does."""
    from .cities import tokyo
    z = zipfile.ZipFile(path)
    out = []
    for n in z.namelist():
        if not n.startswith("timetable-"):
            continue
        for t in json.loads(z.read(n).decode("utf-8")):
            rw = tokyo._short(t["odpt:railway"], "Railway")
            rows = [(tokyo._secs(o.get("odpt:departureTime") or o.get("odpt:arrivalTime"), 3 * 3600),
                     tokyo._short(o.get("odpt:departureStation") or o.get("odpt:arrivalStation"), "Station")) for o in t["odpt:trainTimetableObject"]]
            num = t["odpt:trainNumber"]
            out.append({"tid": f"{rw}:{num}", "service": tokyo._short(t["odpt:calendar"], "Calendar"), "line": tokyo.BY_RAILWAY[rw], "d": 0,
                        "label": tokyo._direction(rw, t["odpt:railDirection"]), "run": num, "stops": rows, "rt": f"{rw}:{num}"})
    return out


def build_odpt(path, city, prof, start, end):
    """A made-up ODPT timetable zip for Tokyo, in ODPT's own JSON format."""
    from .cities import tokyo
    files = {}
    stations = {op: [] for op in tokyo.OPERATORS}
    for rw, seq in prof["railways"].items():
        op = rw.split(".")[0]
        if op not in stations:
            continue                              # an operator that isn't graded (Tokyo Metro)
        for sid in seq:
            la, lo = prof["coords"][sid]
            stations[op].append({"owl:sameAs": f"odpt.Station:{sid}", "odpt:railway": f"odpt.Railway:{rw}", "dc:title": prof["names"][sid],
                                 "odpt:stationTitle": {"en": prof["names"][sid]}, "geo:lat": la, "geo:long": lo})
    for L in city.LINES:
        for ri, rw in enumerate(L["railways"]):
            seq = prof["railways"][rw]
            hwp = prof["branch_headway"] if ri else prof["headway"][L["id"]]
            code = "ABCDEFGHIJKLMN"[[x["id"] for x in city.LINES].index(L["id"])] + ("B" if ri else "")
            exp = TOKYO_EXPRESS.get(rw)
            trains = []
            for cal in ("Weekday", "SaturdayHoliday"):
                weekend = cal != "Weekday"
                for d in (0, 1):
                    stops = seq if d == 0 else seq[::-1]
                    term = stops[-1].split(".")[-1]
                    t, k = 5 * 3600 + d * 120, 0
                    while t < 24.5 * 3600:
                        hw = _headway(hwp, int(t // 3600), weekend) or 6
                        k += 1
                        express = exp and k % 3 == 0 and not (7 <= t / 3600 < 9.5 and not weekend)
                        tt, objs = t, []
                        for i, s in enumerate(stops):
                            if express and s.split(".")[-1] in exp[1] and 0 < i < len(stops) - 1:
                                tt += prof["travel"](s, stops[i + 1]) - 25 if i + 1 < len(stops) else 0
                                continue
                            hhmm = f"{int(tt // 3600) % 24:02d}:{int(tt % 3600 // 60):02d}"
                            key = "Arrival" if i == len(stops) - 1 else "Departure"
                            objs.append({f"odpt:{key[0].lower() + key[1:]}Time": hhmm, f"odpt:{key[0].lower() + key[1:]}Station": f"odpt.Station:{s}"})
                            if i + 1 < len(stops):
                                tt += prof["travel"](s, stops[i + 1])
                        num = f"{code}{k:04d}{'S' if d == 0 else 'N'}{'H' if weekend else ''}"
                        trains.append({"owl:sameAs": f"odpt.TrainTimetable:{rw}.{num}.{cal}", "odpt:operator": f"odpt.Operator:{rw.split('.')[0]}",
                                       "odpt:railway": f"odpt.Railway:{rw}", "odpt:railDirection": f"odpt.RailDirection:{rw.split('.')[0]}.{term}",
                                       "odpt:calendar": f"odpt.Calendar:{cal}", "odpt:trainNumber": num,
                                       "odpt:trainType": f"odpt.TrainType:{rw.split('.')[0]}.{'Rapid' if express else 'Local'}",
                                       "odpt:trainTimetableObject": objs})
                        t += hw * 60
            files[f"timetable-{rw}.json"] = trains
    for op, v in stations.items():
        files[f"stations-{op}.json"] = v
    files["calendars.json"] = []
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, json.dumps(data, ensure_ascii=False))


def _headway(hw, h, weekend):
    pk, md, ev, ov = hw
    if h >= 25 or h < 4:
        v = ov
    elif not weekend and (6 <= h < 9 or 15 <= h < 18):
        v = pk
    elif 6 <= h < 18:
        v = md
    else:
        v = ev
    return v * 1.3 if v and weekend else v


def build_gtfs(path, city, prof, start, end):
    rows = {k: [] for k in ("routes", "stops", "trips", "stop_times", "calendar")}
    rows["routes"].append("route_id,route_short_name,route_long_name,route_type,route_color")
    for L in city.LINES:
        rows["routes"].append(f"{L['gtfs'][0]},{L['name']},{L['title']},1,{L['color'][1:]}")
    rows["stops"].append("stop_id,stop_name,parent_station,location_type,stop_lat,stop_lon")
    used = sorted({s for pl in prof["patterns"].values() for _, seq, _, _ in pl for s in seq})
    for s in used:
        la, lo = (prof.get("coords") or {}).get(s, ("", ""))
        rows["stops"].append(f"{s},\"{prof['names'][s]}\",,1,{la},{lo}")
        for d in (0, 1):
            rows["stops"].append(f"{prof['platform'](s, d)},\"{prof['names'][s]}\",{s},0,{la},{lo}")
    rows["calendar"].append("service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date")
    for sid, days in (("WK", "1,1,1,1,1,0,0"), ("SA", "0,0,0,0,0,1,0"), ("SU", "0,0,0,0,0,0,1")):
        rows["calendar"].append(f"{sid},{days},{start:%Y%m%d},{end:%Y%m%d}")
    rows["trips"].append("route_id,service_id,trip_id,direction_id,trip_headsign")
    rows["stop_times"].append("trip_id,arrival_time,departure_time,stop_id,stop_sequence")
    for L in city.LINES:
        lid, route = L["id"], L["gtfs"][0]
        hwp = prof["headway"][lid]
        pl = prof["patterns"].get(lid, [])
        for sid in ("WK", "SA", "SU"):
            weekend = sid != "WK"
            for pi, (pname, seq, peak_only, weekday_only) in enumerate(pl):
                if (peak_only or weekday_only) and weekend or len(seq) < 2:
                    continue
                for d in (0, 1):
                    stops = (seq[::-1] if d == 0 else seq) if prof.get("reverse_listed") else (seq if d == 0 else seq[::-1])
                    t = (3 * 3600 if hwp[3] else 4.5 * 3600) + 30
                    end_t = 27 * 3600 if hwp[3] else 25.5 * 3600
                    k = 0
                    while t < end_t:
                        hw = _headway(hwp, int(t // 3600), weekend)
                        if peak_only and not (6.5 <= t / 3600 < 9 or 16 <= t / 3600 < 18.5):
                            hw = None
                        if hw is None:
                            t += 600; continue
                        if lid in prof["branch_split"]:
                            hw *= 2
                        k += 1
                        t_org = t + d * 90 + pi * hw * 60 / len(pl)
                        trip = prof["static_trip"](sid, route, d, t_org, pname, k)
                        rows["trips"].append(f"{route},{sid},{trip},{d},\"{prof['names'][stops[-1]]}\"")
                        tt = t_org
                        for i, s in enumerate(stops):
                            ts = f"{int(tt // 3600):02d}:{int(tt % 3600 // 60):02d}:{int(tt % 60):02d}"
                            rows["stop_times"].append(f"{trip},{ts},{ts},{prof['platform'](s, d)},{i + 1}")
                            if i + 1 < len(stops):
                                tt += prof["travel"](s, stops[i + 1])
                        t += hw * 60
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in rows.items():
            z.writestr(k + ".txt", "\n".join(v) + "\n")


def simulate(root, city, prof, sched_path, days, seed=7):
    rnd = random.Random(seed)
    cid = city.CITY["id"]
    all_trips = prof["trips"](sched_path, city, prof)
    off_sd = prof.get("offset_sd", 70)
    dmu, dsd = prof.get("drift", (4, 18))
    first = days[0]
    for date in days:
        di = (date - first).days
        week = 0 if di < 7 else 1
        active_sv = prof["active"](date)
        base = _base(date, city)
        events = [e for e in prof["events"] if e[0] == di]
        runs = []
        n = 0
        for tr in all_trips:
            if tr["service"] not in active_sv:
                continue
            line, st = tr["line"], tr["stops"]
            t0 = st[0][0]
            g = prof["ghost"][line][week]
            extra = 0
            for _, ln, es, mins, dly, gs, _h in events:
                if ln == line and es - 1200 <= t0 <= es + mins * 60:
                    g = max(g, gs); extra = dly * 60 * (0.4 + 0.6 * rnd.random())
            if rnd.random() < g:
                continue                                        # a ghost: scheduled, never ran
            n += 1
            off, drift, pts = rnd.gauss(0, off_sd) + extra, 0, []
            for t, s in st:
                drift += rnd.gauss(dmu, dsd)
                pts.append((t + off + drift, s, off + drift))
            runs.append((pts[0][0] - 60, pts[-1][0], line, tr["run"] or prof["run"](line, n, t0, tr["d"]), tr["label"], pts,
                         st[-1][1], tr["rt"]))
        runs.sort(key=lambda r: r[0])
        outage = (25 * 3600 + 600, 25 * 3600 + 3000) if di == prof["outage_day"] else None
        path = raw_path(root, cid, date)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        active, ri = [], 0
        with gzip.open(path, "wt", encoding="utf-8") as f:
            for k in range(1440):
                sec = 3 * 3600 + k * 60 + rnd.randint(0, 3)
                while ri < len(runs) and runs[ri][0] <= sec:
                    active.append([runs[ri], 0]); ri += 1
                active = [a for a in active if a[0][1] >= sec]
                if outage and outage[0] <= sec <= outage[1]:
                    continue
                trains = []
                for a in active:
                    r = a[0]; pts = r[5]
                    while a[1] < len(pts) - 1 and pts[a[1]][0] <= sec:
                        a[1] += 1
                    p = pts[a[1]]
                    dly = 1 if prof["flag_delays"] and p[2] > prof.get("delay_flag_s", 360) else 0
                    trains.append([r[2], r[3], r[4], p[1], prof["names"].get(r[6], r[6]), dly, r[7]])
                f.write(json.dumps({"t": round(base + sec), "tr": trains}, separators=(",", ":")) + "\n")
        with gzip.open(raw_path(root, cid, date, "alerts"), "wt", encoding="utf-8") as f:
            for _, ln, es, mins, dly, gs, head in events:
                for k in range(0, mins + 1, 10):            # posted every 10 minutes while it lasts
                    f.write(json.dumps({"t": round(base + es + 300 + k * 60), "alerts": [{
                        "id": f"S{date:%m%d}{ln}", "headline": head, "impact": "Delays", "lines": [ln], "significant": True}]}) + "\n")
