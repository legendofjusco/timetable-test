"""Read an agency's GTFS schedule and answer: which trains were scheduled to pass each station, when.

Only the city's rail routes are kept (other rows are skipped while streaming, so large feeds stay cheap).
A service day runs from 3:00 am to 3:00 am. Times are seconds after midnight of the service date, so
1:30 am the next morning is 91800. Early-morning trips the agency files under the next date are pulled in.
"""
import csv
import datetime
import io
import json
import os
import zipfile


def _open(src, name):
    if os.path.isdir(src):
        return open(os.path.join(src, name), newline="", encoding="utf-8-sig")
    z = zipfile.ZipFile(src)
    return io.TextIOWrapper(z.open(name), encoding="utf-8-sig", newline="")


def _rows(src, name):
    try:
        f = _open(src, name)
    except (KeyError, FileNotFoundError):
        return
    with f:
        yield from csv.DictReader(f)


_FIXED_TIME = (1980, 1, 1, 0, 0, 0)          # so the same timetable always zips to the same bytes
# the columns scoring reads; a trimmed copy keeps only these (files not listed keep every column)
_COLUMNS = {"routes.txt": {"route_id", "route_short_name", "route_long_name", "route_type"},
            "trips.txt": {"route_id", "service_id", "trip_id", "direction_id", "trip_headsign"},
            "stop_times.txt": {"trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence", "pickup_type", "drop_off_type"},
            "stops.txt": {"stop_id", "stop_name", "stop_lat", "stop_lon", "location_type", "parent_station"}}


def trim(src, dst, route_ids):
    """Copy a GTFS zip keeping only what's needed to score the given routes: their trips, stop times, stops
    (with parent stations) and service calendars. Shapes, buses and everything else are dropped.
    Rows are streamed straight into the new file, so even a very large timetable needs little memory."""
    route_ids = set(route_ids)
    tmp = dst + ".part"

    def copy(z, name, keep, collect=None):
        """Stream the rows of one file that pass keep() into the new zip; collect(row, idx) sees each kept row."""
        try:
            f = _open(src, name)
        except (KeyError, FileNotFoundError):
            return
        with f:
            r = csv.reader(f)
            head = next(r, None)
            if head is None:
                return
            idx = {h: i for i, h in enumerate(head)}
            cols = [i for i, h in enumerate(head) if h in _COLUMNS.get(name, head)]
            zi = zipfile.ZipInfo(name, _FIXED_TIME)
            zi.compress_type = zipfile.ZIP_LZMA
            with z.open(zi, "w", force_zip64=True) as raw, io.TextIOWrapper(raw, encoding="utf-8", newline="") as out:
                w = csv.writer(out, lineterminator="\n")
                w.writerow([head[i] for i in cols])
                for row in r:
                    if keep(row, idx):
                        if collect:
                            collect(row, idx)
                        w.writerow([row[i] for i in cols if i < len(row)])

    tid, svc, used = set(), set(), set()
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_LZMA) as z:
        for name in ("agency.txt", "feed_info.txt"):
            copy(z, name, lambda row, i: True)
        copy(z, "routes.txt", lambda row, i: row[i["route_id"]] in route_ids)
        copy(z, "trips.txt", lambda row, i: row[i["route_id"]] in route_ids,
             lambda row, i: (tid.add(row[i["trip_id"]]), svc.add(row[i["service_id"]])))
        copy(z, "stop_times.txt", lambda row, i: row[i["trip_id"]] in tid, lambda row, i: used.add(row[i["stop_id"]]))
        parents = {row["parent_station"] for row in _rows(src, "stops.txt") if row["stop_id"] in used and row.get("parent_station")}
        copy(z, "stops.txt", lambda row, i: row[i["stop_id"]] in used or row[i["stop_id"]] in parents)
        copy(z, "calendar.txt", lambda row, i: row[i["service_id"]] in svc)
        copy(z, "calendar_dates.txt", lambda row, i: row[i["service_id"]] in svc)
    os.replace(tmp, dst)


def content_hash(path):
    """A fingerprint of a zip's contents (names and bytes), ignoring when it was made."""
    import hashlib
    h = hashlib.sha256()
    with zipfile.ZipFile(path) as z:
        for name in sorted(z.namelist()):
            h.update(name.encode()); h.update(z.read(name))
    return h.hexdigest()


def _secs(t):
    h, m, s = (int(x) for x in t.strip().split(":"))
    return h * 3600 + m * 60 + s


def active_services(src, date):
    ymd = date.strftime("%Y%m%d")
    dow = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"][date.weekday()]
    on = set()
    for r in _rows(src, "calendar.txt"):
        if r["start_date"] <= ymd <= r["end_date"] and r[dow] == "1":
            on.add(r["service_id"])
    for r in _rows(src, "calendar_dates.txt"):
        if r["date"] == ymd:
            (on.add if r["exception_type"] == "1" else on.discard)(r["service_id"])
    return on


def active_trip_count(src, date):
    """How many trips in a timetable run on a given day."""
    on = active_services(src, date)
    return sum(1 for r in _rows(src, "trips.txt") if r["service_id"] in on) if on else 0


def _subseq(a, b):
    """True if every stop of a appears in b, in order."""
    it = iter(b)
    return all(x in it for x in a)


def _split_round_trips(entries):
    """CTA files a Loop line's run (Kimball - Loop - Kimball) as one trip that passes its stations twice.
    Split it where it turns back, so each half is an ordinary one-way trip: the way out keeps the trip's
    direction, the way back gets its own."""
    out = []
    for tid, line, d, rr in entries:
        seen, cut = set(), None
        for i, (_, st) in enumerate(rr):
            if st in seen:
                cut = i
                break
            seen.add(st)
        if cut is None or cut < 2:
            out.append((tid, line, d, rr))
            continue
        out.append((tid, line, d, rr[:cut]))
        out.append((tid + "~back", line, f"{d}~back", rr[cut - 1:]))
    return out


def _orient(entries):
    """Some agencies file both directions of a line under one direction id (CTA does for the Purple and Yellow
    Lines). A trip running the other way through the same stations then gets compared with the wrong trains.
    Within a direction, a trip that runs exactly backwards through at least three stations of the direction's
    longest trip (one that never visits a station twice, so loops through downtown aren't mistaken for it) moves to
    the line's other direction that runs that way, or to a direction of its own."""
    by = {}
    for e in entries:
        by.setdefault((e[1], e[2]), []).append(e)

    def plain(rr):
        sts = [st for _, st in rr]
        return len(set(sts)) == len(sts)

    refs = {}
    for k, es in by.items():
        ok = [e[3] for e in es if plain(e[3])]
        if ok:
            refs[k] = max(ok, key=len)

    def backwards(rr, ref):
        """True when rr visits at least three of ref's stations, every one of them in the opposite order."""
        if not plain(rr):
            return False
        pos = {st: i for i, (_, st) in enumerate(ref)}
        idx = [pos[st] for _, st in rr if st in pos]
        return len(idx) >= 3 and all(a > b for a, b in zip(idx, idx[1:]))

    out = []
    for (line, d), es in by.items():
        ref = refs.get((line, d))
        back = [e for e in es if ref and backwards(e[3], ref)]
        if not back:
            out += es
            continue
        others = [k for k in refs if k[0] == line and k[1] != d and backwards(refs[k], ref)]
        target = others[0][1] if others else f"{d}r"
        keep = {id(e) for e in back}
        out += [e for e in es if id(e) not in keep] + [(tid, ln, target, rr) for tid, ln, _, rr in back]
    return out


def assemble(entries, names, city, date, coords=None):
    """entries: (trip id, line, direction, [(secs, station), ...]) already placed on this service day.
    Any schedule format (GTFS, ODPT, ...) ends up here, so scoring never needs to know the source format."""
    out, keyed = {}, {}
    if city.CITY.get("split_round_trips"):
        entries = _split_round_trips(entries)
    entries = _orient(entries)
    for tid, line, d, rr in entries:
        L = out.setdefault(line, {"dirs": {}, "trips": 0})
        L["trips"] += 1
        D = L["dirs"].setdefault(d, {"seq": [], "events": {}, "spans": [], "skip": set(), "pats": set(), "offs": {}})
        seq = [st for _, st in rr]
        D["pats"].add(tuple(seq))
        if len(set(seq)) < len(seq):
            D["skip"].update(st for st in seq if seq.count(st) > 1)   # a loop passes one station twice: leave it out
        if len(seq) > len(D["seq"]):
            D["seq"] = seq
        for t, st in rr[1:-1]:                     # a train starting or ending its trip at a station never "passes" it
            D["events"].setdefault(st, []).append(t)
            D["offs"].setdefault(rr[-1][1], {}).setdefault(st, []).append(t - rr[0][0])
        D["spans"].append((rr[0][0], rr[-1][0]))
        k = city.trip_key(tid)
        if k:
            keyed[k] = [line, d, [[st, t] for t, st in rr]]
    for L in out.values():
        for D in L["dirs"].values():
            for v in D["events"].values():
                v.sort()
            ev = sorted([(a, 1) for a, b in D["spans"]] + [(b, -1) for a, b in D["spans"]])
            n = best = 0
            for _, k in ev:
                n += k; best = max(best, n)
            D["max_concurrent"] = best
            # by the station a trip ends at: how long after leaving its first station a train usually reaches each
            # station (for feeds that never name the station after it, so the passing time is worked out from when
            # the trip began)
            D["offset"] = {end: {st: sorted(v)[len(v) // 2] for st, v in o.items()} for end, o in D.pop("offs").items()}
            D["skip"] = sorted(D["skip"])
            del D["spans"]
            # every distinct stop pattern (branches, short turns), minus those that only skip stops of a longer one
            pats = sorted(D.pop("pats"), key=len, reverse=True)
            keep = []
            for p in pats:
                if not any(_subseq(p, q) for q in keep):
                    keep.append(p)
            D["patterns"] = [list(p) for p in keep]
    used = {st for L in out.values() for D in L["dirs"].values()
            for st in list(D["events"]) + D["seq"] + [x for P_ in D.get("patterns", []) for x in P_]}
    coords = coords or {}
    return {"date": date.isoformat(), "lines": out, "names": {k: v for k, v in names.items() if k in used},
            "coords": {k: v for k, v in coords.items() if k in used}, "trips": keyed}


CACHE_VERSION = 7


def load_schedule(src, date, city, cache_dir=None):
    """Schedule for one service day:
    { "lines": { line_id: { "trips": n, "dirs": { "0": {"seq": [...], "events": {station: [secs...]}, "max_concurrent": n}, "1": ... } } },
      "names": {station: name}, "trips": {trip key: [line, dir, [[station, secs], ...]]}  (only when the city matches trips) }"""
    if cache_dir:
        # the cache name carries a version: when the way schedules are read changes, old copies are ignored
        # named after the timetable copy too, so scoring a day against a different copy never reuses the wrong one
        cp = os.path.join(cache_dir, f"schedule-{city.CITY['id']}-{date.isoformat()}-{os.path.basename(src).split('.')[0]}-v{CACHE_VERSION}.json")
        if os.path.exists(cp) and os.path.getmtime(cp) >= os.path.getmtime(src):
            return json.load(open(cp, encoding="utf-8"))
    if hasattr(city, "load_schedule"):              # a city whose agency doesn't publish GTFS reads its own format
        res = city.load_schedule(src, date, assemble)
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)
            json.dump(res, open(cp, "w", encoding="utf-8"))
        return res
    day0 = city.CITY["service_day_start_h"] * 3600
    today, tomorrow = active_services(src, date), active_services(src, date + datetime.timedelta(days=1))
    by_route = {r: L["id"] for L in city.LINES for r in L["gtfs"]}
    parent, names, coords = {}, {}, {}
    for r in _rows(src, "stops.txt"):
        parent[r["stop_id"]] = r.get("parent_station") or r["stop_id"]
        if not r.get("parent_station"):
            names[r["stop_id"]] = r.get("stop_name", r["stop_id"])
            try:
                coords[r["stop_id"]] = [round(float(r["stop_lat"]), 5), round(float(r["stop_lon"]), 5)]
            except (KeyError, TypeError, ValueError):
                pass
    trips = {}
    for r in _rows(src, "trips.txt"):
        line = by_route.get(r["route_id"])
        if not line:
            continue
        which = (1 if r["service_id"] in today else 0) + (2 if r["service_id"] in tomorrow else 0)
        if which:
            trips[r["trip_id"]] = (line, str(r.get("direction_id") or "0"), which)
    stops = {}
    for r in _rows(src, "stop_times.txt"):
        tid = r["trip_id"]
        if tid not in trips:
            continue
        if r.get("pickup_type") == "1" and r.get("drop_off_type") == "1":
            continue                                # a station the train runs through without stopping (Sydney expresses)
        t = r.get("arrival_time") or r.get("departure_time")
        if t:
            stops.setdefault(tid, []).append((int(r["stop_sequence"]), _secs(t), parent.get(r["stop_id"], r["stop_id"])))
    entries = []
    for tid, rows in stops.items():
        line, d, which = trips[tid]
        rows.sort()
        # a trip belongs to this service day if it starts at or after 3 am today, or before 3 am tomorrow
        if which & 1 and rows[0][1] >= day0:
            entries.append((tid, line, d, [(t, st) for _, t, st in rows]))
        if which & 2 and rows[0][1] < day0:
            entries.append((tid, line, d, [(t + 86400, st) for _, t, st in rows]))
    res = assemble(entries, names, city, date, coords)
    # platform -> station, for live feeds that report platforms (WMATA) rather than stations
    res["parents"] = {k: v for k, v in parent.items() if k != v and v in res["names"]}
    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)
        json.dump(res, open(cp, "w", encoding="utf-8"))
    return res
