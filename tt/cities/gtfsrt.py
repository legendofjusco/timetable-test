"""Shared readers for standard GTFS-realtime feeds (Boston, San Francisco; Washington uses the same pieces)."""
import re
import time

from .newyork import _fields
from .washington import DISRUPTIVE, PLANNED, _text, _trip


PLANNED_WORDS = re.compile(r"accessibility|construction|planned|scheduled|maintenance|track work|\bwork\b|shuttle buses replace|closed for", re.I)
# planned work that takes service away, shown as planned work on the line pages (never part of the grade)
WORK_WORDS = re.compile(r"construction|planned|maintenance|track work|\bwork\b|shuttle buses replace|closed for", re.I)


def trip_updates(data):
    """-> [(trip descriptor, [stop ids still ahead])] from a TripUpdates feed."""
    out = []
    for f, ent in _fields(data):
        if f != 2:
            continue
        for g, v in _fields(ent):
            if g != 3:
                continue
            trip, stops = None, []
            for h, w in _fields(v):
                if h == 1:
                    trip = _trip(w)
                elif h == 2:
                    sid = next((x.decode() for k, x in _fields(w) if k == 4), "")
                    if sid:
                        stops.append(sid)
            if trip and trip["trip_id"]:
                out.append((trip, stops))
    return out


def alerts(data, by_route, now=None):
    """Alerts in effect right now, as Timetable Test records them. Significant = riders lost service and it wasn't planned work."""
    now = now or time.time()
    out = []
    for f, ent in _fields(data):
        if f != 2:
            continue
        aid, alert = "", None
        for g, v in _fields(ent):
            if g == 1:
                aid = v.decode()
            elif g == 5:
                alert = v
        if alert is None:
            continue
        routes, cause, effect, head, desc, periods = set(), 0, 0, "", "", []
        for h, w in _fields(alert):
            if h == 1:                                  # active_period: start, end
                p = {k: x for k, x in _fields(w) if k in (1, 2)}
                periods.append((p.get(1, 0), p.get(2, 0)))
            elif h == 5:
                for k, x in _fields(w):
                    if k == 2:
                        routes.add(x.decode())
            elif h == 6:
                cause = w
            elif h == 7:
                effect = w
            elif h == 10:
                head = _text(w)
            elif h == 11:
                desc = _text(w)
        if periods and not any((a or 0) <= now and (not b or now <= b) for a, b in periods):
            continue                                    # announced for later, or already over
        lines = sorted({by_route[r] for r in routes if r in by_route})
        # planned work isn't always marked as such: anything running for over a day, or described as works or a
        # scheduled closure, isn't counted as an unplanned disruption
        started = min((a for a, _ in periods if a), default=now)
        planned = cause in PLANNED or now - started > 86400 or bool(PLANNED_WORDS.search(f"{head} {desc}"))
        out.append({"id": aid, "headline": head or desc, "impact": DISRUPTIVE.get(effect, "Other"), "lines": lines,
                    "significant": bool(lines) and effect in DISRUPTIVE and not planned,
                    "work": bool(lines) and effect in DISRUPTIVE and (cause in PLANNED or bool(WORK_WORDS.search(f"{head} {desc}")))})
    return out
