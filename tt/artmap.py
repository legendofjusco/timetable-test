"""Timetable files for the neon 'L' map at neon-avocado.com/neon-l/.

The map moves its trains along CTA's published timetable (no live data, so no API calls from visitors).
Each night this writes the coming service days as compact JSON:
  {"date": "2026-10-12", "lines": [...line ids...], "stations": [...map station ids...],
   "trips": [[line index, first time, [station indexes], [seconds after the previous stop]], ...]}
Times are seconds after midnight of the service date in Chicago; a service day runs 3:00 am to 3:00 am.
"""
import datetime
import json
import os
from zoneinfo import ZoneInfo

from .gtfs import _rows, _secs, active_services


def service_day(src, city, date):
    """Every trip of the city's lines on one service day: [(line id, [(secs, station), ...])]."""
    day0 = city.CITY["service_day_start_h"] * 3600
    today, tomorrow = active_services(src, date), active_services(src, date + datetime.timedelta(days=1))
    by_route = {r: L["id"] for L in city.LINES for r in L["gtfs"]}
    parent = {}
    for r in _rows(src, "stops.txt"):
        parent[r["stop_id"]] = r.get("parent_station") or r["stop_id"]
    trips = {}
    for r in _rows(src, "trips.txt"):
        line = by_route.get(r["route_id"])
        if not line:
            continue
        which = (1 if r["service_id"] in today else 0) + (2 if r["service_id"] in tomorrow else 0)
        if which:
            trips[r["trip_id"]] = (line, which)
    stops = {}
    for r in _rows(src, "stop_times.txt"):
        if r["trip_id"] in trips:
            t = r.get("arrival_time") or r.get("departure_time")
            if t:
                stops.setdefault(r["trip_id"], []).append((int(r["stop_sequence"]), _secs(t), parent.get(r["stop_id"], r["stop_id"])))
    out = []
    for tid, rows in stops.items():
        line, which = trips[tid]
        rows.sort()
        if which & 1 and rows[0][1] >= day0:
            out.append((line, [(t, st) for _, t, st in rows]))
        if which & 2 and rows[0][1] < day0:
            out.append((line, [(t + 86400, st) for _, t, st in rows]))
    out.sort(key=lambda x: x[1][0][0])
    return out


def write(src, city, out_dir, days=2):
    """Write schedule-<date>.json for today's service day and the next ones; remove older files."""
    os.makedirs(out_dir, exist_ok=True)
    now = datetime.datetime.now(ZoneInfo(city.CITY["tz"]))
    first = (now - datetime.timedelta(hours=city.CITY["service_day_start_h"])).date()
    keep = set()
    for i in range(days):
        d = first + datetime.timedelta(days=i)
        trips = service_day(src, city, d)
        lines = [L["id"] for L in city.LINES]
        stations = sorted({st for _, rr in trips for _, st in rr})
        si = {s: i for i, s in enumerate(stations)}
        packed = []
        for line, rr in trips:
            times = [t for t, _ in rr]
            packed.append([lines.index(line), times[0], [si[st] for _, st in rr], [b - a for a, b in zip(times, times[1:])]])
        name = f"schedule-{d.isoformat()}.json"
        json.dump({"date": d.isoformat(), "tz": city.CITY["tz"], "lines": lines, "stations": [int(s) if s.isdigit() else s for s in stations],
                   "trips": packed}, open(os.path.join(out_dir, name), "w", encoding="utf-8"), separators=(",", ":"))
        keep.add(name)
    for f in os.listdir(out_dir):
        if f.startswith("schedule-") and f not in keep:
            os.remove(os.path.join(out_dir, f))
    return sorted(keep)
