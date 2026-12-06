"""Score one service day: compare what an agency scheduled with what its live feed showed.

How a train is "seen" at a station: each minute the live feed reports every train's next station.
When that changes from A to B, the train has just passed A. Stations skipped between two polls are
filled in from the scheduled stop order. Terminal stations are left out (trains appear and vanish there).

Per line, per day, this produces sums (so any week can be added up exactly):
  delivered   = trains seen / trains scheduled, station by station and hour by hour (extra trains don't count)
  excess wait = how much longer the average rider waited than the schedule promised (minutes)
  bunching    = share of gaps between trains shorter than a quarter of the scheduled gap
  delays      = share of runs the feed flagged delayed (Chicago), or trips over 5 min late against their own timetable
                (cities whose feed names the timetabled trip: New York, Tokyo)
  alerts      = significant unplanned disruptions in the agency's alerts
and the incidents (receipts) behind the worst moments.
Minutes when the collector was down are left out of both sides.
"""
import bisect
import datetime
import json
import os
import statistics
import zlib
from collections import defaultdict
from zoneinfo import ZoneInfo

from .collect import raw_path

MAX_POLL_GAP = 150          # seconds; a longer silence counts as the collector being down
SEG_BREAK = 600             # a run unseen this long starts a new trip
LATE = 300                  # a trip more than 5 minutes behind its timetable counts as late


def sched_gap_day(dirs, ref, start=7 * 3600, end=19 * 3600):
    """Median scheduled gap (seconds) between trains in the same direction at one station, start to end of day."""
    gaps = []
    for D in dirs.values():
        ts = sorted(t for t in D["events"].get(ref, []) if start <= t < end)
        k = _ways(D.get("patterns", []), ref)          # 2 when trips both ways share one direction id (CTA Yellow, Purple)
        gaps += [b - a for a, b in zip(ts, ts[k:]) if b > a]
    return statistics.median(gaps) if gaps else None


def _ways(patterns, ref):
    """How many travel directions pass ref among one direction's stop patterns: 1, or 2 if some run the other way."""
    seen = []
    for P in patterns:
        if ref not in P:
            continue
        i = P.index(ref)
        for Q, j in seen:
            common = [x for x in P if x != ref and x in Q]
            if common and (P.index(common[0]) - i) * (Q.index(common[0]) - j) < 0:
                return 2
        seen.append((P, i))
    return 1


def _base(date, city):
    return datetime.datetime(date.year, date.month, date.day, tzinfo=ZoneInfo(city.CITY["tz"])).timestamp()


def _gunzip_tolerant(data):
    """The collector adds one small gzip block per poll. A crash, power cut or a copy taken mid-write can
    leave one block cut short; read every block that is whole, keep the complete lines of a broken one,
    and carry on with the next block instead of losing the rest of the file."""
    magic, out, i, n = b"\x1f\x8b\x08", [], 0, len(data)
    while i < n:
        if data[i:i + 3] != magic:
            i = data.find(magic, i + 1)
            if i < 0:
                break
        d = zlib.decompressobj(31)
        try:
            chunk = d.decompress(data[i:])
            whole = d.eof
        except zlib.error:
            chunk, whole = b"", False
        if whole:
            out.append(chunk)
            i = n - len(d.unused_data)
        else:
            out.append(chunk[:chunk.rfind(b"\n") + 1])     # complete lines only
            i = data.find(magic, i + 1)
            if i < 0:
                break
    return b"".join(out)


def _load(path):
    out = []
    if os.path.exists(path):
        with open(path, "rb") as f:
            text = _gunzip_tolerant(f.read()).decode("utf-8", errors="replace")
        for ln in text.splitlines():
            ln = ln.strip()
            if ln:
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    pass                          # a half-written line
    return out


def _coverage(polls, base, DAY0):
    """Covered stretches of the service day, as (start, end) in service seconds."""
    lo, hi = DAY0, DAY0 + 86400
    spans, start, prev = [], None, None
    for t in polls:
        s = t - base
        if prev is not None and s - prev > MAX_POLL_GAP:
            spans.append((start, prev)); start = None
        if start is None:
            start = s
        prev = s
    if start is not None:
        spans.append((start, prev))
    spans = [(max(lo, a - 30), min(hi, b + 30)) for a, b in spans if b > lo and a < hi]
    return spans


def _gaps_in(cov, DAY0):
    """The stretches of the service day the collector wasn't recording, as [start, end] in service seconds."""
    out, t = [], DAY0
    for a, b in zip(cov.a, cov.b):
        if a > t + 1:
            out.append([round(t), round(a)])
        t = max(t, b)
    if t < DAY0 + 86400 - 1:
        out.append([round(t), DAY0 + 86400])
    return out


class Covered:
    def __init__(self, spans):
        self.a = [s[0] for s in spans]; self.b = [s[1] for s in spans]
    def at(self, t):
        i = bisect.bisect_right(self.a, t) - 1
        return i >= 0 and t <= self.b[i]
    def between(self, t0, t1):
        i = bisect.bisect_right(self.a, t0) - 1
        return i >= 0 and t1 <= self.b[i]
    def seconds(self):
        return sum(b - a for a, b in zip(self.a, self.b))


def pick_ref(totals, dirs):
    """The station a line's charts and its timetable promise are shown at: the one with the most scheduled trains.
    On many lines most stations tie (every train stops everywhere), so among stations within 3% of the most, the
    one nearest the middle of the line's longest route is taken, rather than whichever happened to be listed first."""
    if not totals:
        return None
    top = max(totals.values())
    cands = [st for st, n in totals.items() if n >= .97 * top]
    seq = max((D["seq"] for D in dirs.values()), key=len)
    where = {st: i for i, st in enumerate(seq)}
    mid = (len(seq) - 1) / 2
    return min(cands, key=lambda st: (abs(where[st] - mid) if st in where else 10 ** 6, -totals[st], st))


def day_strip(dirs, seen, ref, names, cov, DAY0):
    out = []
    for d, D in dirs.items():
        sch = sorted(round(t) for t in D["events"].get(ref, []) if DAY0 <= t < DAY0 + 86400)
        if not sch or ref in D.get("skip", ()):
            continue
        ob = sorted((round(x[0]), x[1]) for x in seen[d].get(ref, []) if DAY0 <= x[0] < DAY0 + 86400)
        idx = [k for k, t in enumerate(sch) if cov.at(t)]
        ran = match([sch[k] for k in idx], [t for t, _ in ob if cov.at(t)])
        dest = D["seq"][-1]
        out.append({"dir": d, "toward": names.get(dest, dest), "sched": sch, "ran": sorted(idx[k] for k in ran),
                    "seen": [[t, rn] for t, rn in ob]})
    return out


LONG_WAIT = 15 * 60          # a wait between trains longer than this counts as a long wait
UNPROMISED_MARGIN = 5 * 60   # and it's graded when it's this much longer than the timetable's own gap at the time
ON_TIME = (60, 300)          # on time to the exact timetable: up to 1 minute early, up to 5 minutes late


def _next_is(pats, a, b):
    """True when b comes right after a in one of a direction's stop patterns."""
    if not a or not b:
        return False
    for _, pp in pats:
        i, j = pp.get(a), pp.get(b)
        if i is not None and j is not None and j - i == 1:
            return True
    return False


SCORE_VERSION = 8            # raised when scoring changes for every city: each city's last week is re-scored


def score_version(CITY):
    """The scoring version a day file is stamped with: the version for every city, then the city's own."""
    return SCORE_VERSION * 100 + CITY.get("score_version", 0)


def match(sch, obs, early=300, late=900, pairs=False):
    """Match scheduled times to seen times one to one, in order, each pair within 5 min early to 15 min late.
    First the most matches, then the smallest total offset, so a missing train is counted as the train that
    actually didn't come, instead of every later train sliding one slot and the miss landing at the end of the day.
    Returns the indexes of scheduled trains that ran (pairs=True: {scheduled index: seen index})."""
    states = {-1: (0, 0.0, None)}                   # last seen train used -> (matches, total offset, path)
    for i, t in enumerate(sch):
        lo, hi = bisect.bisect_left(obs, t - early), bisect.bisect_right(obs, t + late)
        new = dict(states)
        for last, (c, cost, path) in states.items():
            for j in range(max(lo, last + 1), hi):
                cand = (c + 1, cost + abs(obs[j] - t), (path, i, j))
                cur = new.get(j)
                if cur is None or (cand[0], -cand[1]) > (cur[0], -cur[1]):
                    new[j] = cand
        # states that used only trains seen before this window are interchangeable from here on: keep the best
        old = [(k, v) for k, v in new.items() if k < lo]
        keep = {k: v for k, v in new.items() if k >= lo}
        if old:
            k, v = max(old, key=lambda kv: (kv[1][0], -kv[1][1]))
            keep[k] = v
        # drop a state another one beats on every count
        items = sorted(keep.items())
        pruned, best = {}, None
        for k, v in items:
            if best is None or (v[0], -v[1]) > best:
                pruned[k] = v; best = (v[0], -v[1])
        states = pruned
    c, cost, path = max(states.values(), key=lambda v: (v[0], -v[1]))
    ran = {}
    while path:
        path, i, j = path
        ran[i] = j
    return ran if pairs else set(ran)


def score_day(city, date, schedule, root, keep_evidence=True):
    CITY, LINES, cid = city.CITY, city.LINES, city.CITY["id"]
    DAY0 = CITY["service_day_start_h"] * 3600
    base = _base(date, city)
    snaps = _load(raw_path(root, cid, date))
    good = [s for s in snaps if "tr" in s]
    good.sort(key=lambda s: s["t"])
    cov = Covered(_coverage([s["t"] for s in good], base, DAY0))
    completeness = cov.seconds() / 86400
    sched_lines = schedule["lines"]
    names = schedule.get("names", {})
    strips = schedule.get("trips") or {}
    rt_key = getattr(city, "rt_key", None)
    parents = schedule.get("parents") or {}

    # ---- per line: tracks of each run ----
    tracks = defaultdict(lambda: defaultdict(list))      # line -> (run, trip) -> [(sec, dir, next, dest, dly)]
    for s in good:
        sec = s["t"] - base
        for line, rn, trdr, nxt, dest, dly, trip in s["tr"]:
            if parents:
                nxt, dest = parents.get(nxt, nxt), parents.get(dest, dest)
            if trdr in ("?", "", None) and trip and hasattr(city, "direction"):
                trdr = city.direction(trip) or trdr       # older New York data: shuttle directions came through as "?"
            if line and rn and nxt:
                tracks[line][(rn, trip)].append((sec, trdr, nxt, dest, dly))
    if hasattr(city, "fix_tracks"):                     # a feed that files some trains under the wrong line (London)
        city.fix_tracks(tracks, sched_lines)

    day = {"date": date.isoformat(), "city": CITY["id"], "completeness": round(completeness, 4), "lines": {}, "incidents": [], "names": names,
           "uncovered": _gaps_in(cov, DAY0), "strips": 1, "score_version": score_version(CITY)}
    # the shape of each line, for the city map: each direction's stop order (a reverse duplicate is dropped)
    shapes, coords = {}, schedule.get("coords", {})
    for lid, S in sched_lines.items():
        seqs = []
        for D in S["dirs"].values():
            for pat in D.get("patterns", [D["seq"]]):
                sq = [st for st in pat if st in coords]
                if len(sq) >= 2 and sq not in seqs and sq[::-1] not in seqs:
                    seqs.append(sq)
        if seqs:
            shapes[lid] = seqs
    day["map"] = shapes
    day["coords"] = {st: coords[st] for sq in shapes.values() for s_ in sq for st in s_}
    for L in LINES:
        lid = L["id"]
        S = sched_lines.get(lid)
        if not S:
            continue
        dirs = S["dirs"]
        pos = {d: {st: i for i, st in enumerate(D["seq"])} for d, D in dirs.items()}
        # every stop pattern of each direction (branches included), for filling in stations passed between polls
        ppos = {d: [(P_, {st: i for i, st in enumerate(P_)}) for P_ in D.get("patterns", [D["seq"]])] for d, D in dirs.items()}

        # segments: a run's continuous stretch in one direction
        # Some feeds flip a train's direction code partway through a trip (CTA does on the Loop lines, more
        # than once), so in those cities the direction of each move comes from the stop order it follows.
        motion = CITY.get("direction_from_motion")

        def split(by_dir):
            out = []
            for (rn, trip), pts in tracks.get(lid, {}).items():
                cur, before = [], None                   # before: the run's last point ahead of this stretch
                for p in pts:
                    if cur and (p[0] - cur[-1][0] > SEG_BREAK or (by_dir and p[1] != cur[-1][1])):
                        out.append((rn, cur, trip, before)); before = cur[-1]; cur = []
                    cur.append(p)
                if cur:
                    out.append((rn, cur, trip, before))
            return out
        segs = split(True)

        # which Train Tracker direction is which scheduled direction: the one the moves agree with
        votes = defaultdict(lambda: defaultdict(int))
        for rn, seg, _, _ in segs:
            for p, q in zip(seg, seg[1:]):
                if p[2] != q[2]:
                    for d, P in pos.items():
                        if p[2] in P and q[2] in P:
                            votes[p[1]][d] += 1 if P[q[2]] > P[p[2]] else -1
        dmap = {}
        obs_dirs = sorted(votes, key=lambda k: -sum(abs(v) for v in votes[k].values()))
        taken = set()
        same = CITY.get("direction_names_match")         # Tokyo: the feed and the timetable name directions the same way
        for od in obs_dirs:
            if same and od in pos:
                dmap[od] = od; taken.add(od); continue
            best = max(votes[od], key=lambda d: (d not in taken, votes[od][d]))
            dmap[od] = best; taken.add(best)
        for od in {p[1] for _, seg, _, _ in segs for p in seg} if same else ():
            if od in pos and od not in dmap:
                dmap[od] = od

        def stops_at_pre(trip, st):
            stt = strips.get(rt_key(trip)) if (strips and rt_key and trip) else None
            return stt is None or any(x == st for x, _ in stt[2])

        # passages: (station -> [(sec, rn, segment index)]) per scheduled direction
        seen = {d: defaultdict(list) for d in dirs}
        in_dir = {d: {st for pat in D.get("patterns", [D["seq"]]) for st in pat} for d, D in dirs.items()}

        def record(d, st, tt, rn, si):
            # a feed can change a train's direction partway (CTA does in the Loop): credit the station to
            # whichever scheduled direction actually stops there
            if st not in in_dir[d]:
                d = next((o for o in dirs if st in in_dir[o] and o != d), d)
            seen[d][st].append((tt, rn, si))
        def moves(p, q):
            """The scheduled direction and stations a move from p's next station to q's passes, or None."""
            best = None
            for d_, pl in ppos.items():
                for pat, pp in pl:
                    a, b = pp.get(p[2]), pp.get(q[2])
                    if a is not None and b is not None and 1 <= b - a <= 4:
                        rank = (b - a, d_ not in (dmap.get(p[1]), dmap.get(q[1])))
                        if best is None or rank < best[0]:
                            best = (rank, d_, pat[a:b])
            return (best[1], best[2]) if best else None

        runs = delayed = 0
        if motion:
            for rn, seg, trip, _ in segs:                # runs and delay flags still counted per direction stretch
                runs += 1
                delayed += 1 if any(p[4] for p in seg) else 0
        for si, (rn, seg, trip, before) in enumerate(split(not motion)):
            d = dmap.get(seg[0][1])
            if motion:
                first_move = next((m for m in (moves(p, q) for p, q in zip(seg, seg[1:]) if p[2] != q[2]) if m), None)
                d = first_move[0] if first_move else d
            if d is None:
                continue
            mine = []
            # a train first seen already past the station after its terminal passed it before the poll caught it
            first = seg[0]
            if cov.at(first[0]):
                cands = [(pat, pp[first[2]]) for pat, pp in ppos[d] if 2 <= pp.get(first[2], -1) <= CITY.get("backfill_max", 3)]
                if len({tuple(pat[:k]) for pat, k in cands}) > 1:
                    # branches join here (Green Line, Garfield): take the branch the run came from, if known
                    cands = [(pat, k) for pat, k in cands if before is not None and before[2] in pat[:k]]
                if len({tuple(pat[:k]) for pat, k in cands}) == 1:
                    pat, k = cands[0]
                    for j in range(1, k):
                        st0 = pat[j]
                        if stops_at_pre(trip, st0):
                            record(d, st0, first[0] - 45 * (k - j), rn, si)
                            mine.append((first[0] - 45 * (k - j), st0))
            # trip-matched cities: only count stations this trip is timetabled to stop at, so an express
            # running through a local station isn't counted as a train there
            st_trip = strips.get(rt_key(trip)) if (strips and rt_key and trip) else None
            stops_at = {stn for stn, _ in st_trip[2]} if st_trip else None
            dir_at = {}
            for p, q in zip(seg, seg[1:]):
                if p[2] == q[2] or q[0] - p[0] > MAX_POLL_GAP:
                    continue
                t = (p[0] + q[0]) / 2
                passed, dd = [p[2]], d
                if motion:
                    m = moves(p, q)
                    if m:
                        dd, passed = m
                else:
                    for pat, pp in ppos[d]:
                        a, b = pp.get(p[2]), pp.get(q[2])
                        if a is not None and b is not None and 1 < b - a <= 4:
                            passed = pat[a:b]            # fill in stations skipped between polls, on the branch it took
                            break
                dir_at[id(q)] = dd
                for k, st in enumerate(passed):
                    if stops_at is not None and st not in stops_at:
                        continue
                    tt = p[0] + (q[0] - p[0]) * (k + .5) / len(passed) if len(passed) > 1 else t
                    record(dd, st, tt, rn, si)
                    mine.append((tt, st))
            # a train that drops out of the feed with the last stop before its terminal still ahead (CTA does
            # this at Forest Park) went on to the terminal: count that last stop. The same when the stop it was
            # heading for is its own end point (BART ends Yellow trains at San Bruno and Pittsburg/Bay Point), or
            # when its end point is the very next station (WMATA Yellow trains that turn at Mt Vernon Sq)
            dd = d
            for i, p in enumerate(seg):
                dd = dir_at.get(id(p), dd)
                if i + 1 < len(seg) and seg[i + 1][0] - p[0] <= MAX_POLL_GAP:
                    continue
                if not cov.at(p[0] + 120) or (stops_at is not None and p[2] not in stops_at):
                    continue
                if (any(len(pat) >= 3 and pat[-2] == p[2] for pat, _ in ppos[dd])
                        or p[3] == p[2] or _next_is(ppos[dd], p[2], p[3])):
                    record(dd, p[2], p[0] + 60, rn, si)
                    mine.append((p[0] + 60, p[2]))
            if strips and rt_key:
                # trip-matched cities: late = more than 5 min behind this trip's own timetable at the last station seen
                if st_trip and mine:
                    when = dict((stn, t) for stn, t in st_trip[2])
                    lat = [(t, t - when[stn]) for t, stn in mine if stn in when]
                    if lat:
                        runs += 1
                        delayed += 1 if max(lat)[1] > LATE else 0
            elif not motion:
                runs += 1
                delayed += 1 if any(p[4] for p in seg) else 0

        # a feed that names the same next station for a whole trip and only flips the destination at each end (CTA's
        # Train Tracker on the Yellow Line since October 2026): each trip between two flips passed that station once,
        # at about the timetabled time after the trip began (the flip, as the train leaves its terminal)
        if lid in CITY.get("flip_lines", ()):
            for (rn, trip), pts in tracks.get(lid, {}).items():
                stretches, cur = [], []
                for p in pts:
                    if cur and (p[3] != cur[-1][3] or p[2] != cur[-1][2] or p[0] - cur[-1][0] > MAX_POLL_GAP):
                        # the train can drop out of the feed while it waits at a terminal: a flip after up to
                        # 30 minutes away is still the same train turning round
                        stretches.append((cur, p[3] != cur[-1][3] and p[2] == cur[-1][2] and p[0] - cur[-1][0] <= 1800,
                                          p[3] != cur[-1][3] and p[0] - cur[-1][0] <= 1800))
                        cur = []
                    cur.append(p)
                for k, (st_, ends_in_flip, _) in enumerate(stretches):
                    # began when the destination changed (the train left a terminal), whether or not the feed also
                    # moved its next station then
                    begun_by_flip = k > 0 and stretches[k - 1][2]
                    if not (ends_in_flip and begun_by_flip):
                        continue                    # only whole trips seen from one terminal to the other
                    x, dest, t1 = st_[0][2], (st_[0][3] or "").lower(), st_[0][0]
                    hit = [(d, offs[x]) for d, D in dirs.items() for end, offs in D.get("offset", {}).items()
                           if x in offs and dest and names.get(end) and (dest in names[end].lower() or names[end].lower() in dest)]
                    if hit and cov.at(t1 + hit[0][1]):
                        record(hit[0][0], x, t1 + hit[0][1], rn, -1)

        # the same train passing the same station twice within 10 minutes is one passage
        for d in seen:
            for st, lst in seen[d].items():
                lst.sort()
                keep, last = [], {}
                for x in lst:
                    if x[1] in last and x[0] - last[x[1]] < 600:
                        continue
                    last[x[1]] = x[0]; keep.append(x)
                seen[d][st] = keep

        # ---- compare station by station ----
        acc = dict(del_num=0, del_den=0, ontime_n=0, ew_obs=0.0, ew_sched=0.0, ew_w=0, bunch_n=0, bunch_den=0)
        # shown, never graded: waits of more than 15 minutes at the busiest station (seen, and in the timetable), and
        # the longest wait of the day there
        long_waits, worst_wait, lw_dirs = [0, 0, 0], None, 0
        hours = defaultdict(lambda: [0, 0])
        by_hour = defaultdict(lambda: [0, 0])          # every station: [scheduled, ran] by the hour each train was due
        by_station = defaultdict(lambda: [0, 0])
        gaps_found, bunches = [], []
        eligible_bunch = {d: dirs[d].get("max_concurrent", 0) >= 3 for d in dirs}
        totals = defaultdict(int)
        # stations the agency's live feed can't report reliably are left out (BART's Antioch extension)
        excluded = set(CITY.get("exclude_stations", ()))
        stations = {d: sorted((st for st in D["events"] if st not in excluded), key=lambda st: pos[d].get(st, 10 ** 6))
                    for d, D in dirs.items()}
        for d, D in dirs.items():
            for st in stations[d]:
                if st not in D.get("skip", ()):
                    totals[st] += len(D["events"].get(st, []))
        ref = pick_ref(totals, dirs)

        # a direction the feed went almost silent on while the line's other direction ran normally (TfL's Piccadilly
        # shuttle, Oct 28 to 30 2026: trains seen reaching Heathrow and back at Acton Town on time, never seen going east
        # in between) isn't counted for or against the line that day: the trains ran, the feed didn't show them
        def counted(d):
            n = m = 0
            for st in stations[d]:
                if st in dirs[d].get("skip", ()):
                    continue
                sch = [t for t in dirs[d]["events"].get(st, []) if DAY0 <= t < DAY0 + 86400 and cov.at(t)]
                obs_cov = sorted(x[0] for x in seen[d].get(st, []) if DAY0 <= x[0] < DAY0 + 86400 and cov.at(x[0]))
                n += len(sch)
                m += len(match(sch, obs_cov, pairs=True)) if sch else 0
            return n, m
        tally = {d: counted(d) for d in dirs}
        silent = {d for d, (n, m) in tally.items() if n >= 100 and m < .05 * n
                  and any(n2 >= 100 and m2 > .8 * n2 for d2, (n2, m2) in tally.items() if d2 != d)}

        for d, D in dirs.items():
            if d in silent:
                continue
            for st in stations[d]:                       # every station a trip passes through, on every branch
                if st in D.get("skip", ()):
                    continue
                sch = [t for t in D["events"].get(st, []) if DAY0 <= t < DAY0 + 86400 and cov.at(t)]
                ob = sorted(x for x in seen[d].get(st, []) if DAY0 <= x[0] < DAY0 + 86400)
                obt = [x[0] for x in ob]
                hs, ho = defaultdict(int), defaultdict(int)
                for t in sch:
                    hs[int(t // 3600)] += 1
                for t in obt:
                    if cov.at(t):
                        ho[int(t // 3600)] += 1
                # each scheduled train is matched to one train seen from 5 min early to 15 min late
                obs_cov = [t for t in obt if cov.at(t)]
                ran = match(sch, obs_cov, pairs=True)
                for k, t in enumerate(sch):
                    acc["del_den"] += 1
                    hb, sb = by_hour[int(t // 3600)], by_station[st]
                    hb[0] += 1; sb[0] += 1
                    if k in ran:
                        acc["del_num"] += 1
                        hb[1] += 1; sb[1] += 1
                        # on time to the exact timetable: 1 minute early to 5 minutes late (shown, never graded)
                        if -ON_TIME[0] <= obs_cov[ran[k]] - t <= ON_TIME[1]:
                            acc["ontime_n"] += 1
                if st == ref:
                    for h, n in hs.items():
                        hours[h][0] += n
                    for h, n in ho.items():
                        hours[h][1] += n
                allsch = D["events"].get(st, [])
                if st == ref and sch:
                    # only while trains are scheduled (first train to last), and only while we were recording
                    first, last = sch[0], sch[-1]
                    lw_dirs += 1
                    for (t0, _, _), (t1, _, _) in zip(ob, ob[1:]):
                        g = t1 - t0
                        if g > LONG_WAIT and t1 > first and t0 < last and cov.between(t0, t1) and g <= 3 * 3600:
                            long_waits[0] += 1
                            i_ = max(1, bisect.bisect_right(allsch, t0))
                            k_ = min(len(allsch) - 1, bisect.bisect_left(allsch, t1))
                            sgs = [allsch[x] - allsch[x - 1] for x in range(i_, k_ + 1)]
                            # graded: a long wait the timetable didn't promise, at least 5 minutes longer than the
                            # longest gap the timetable had at that time
                            if g >= (max(sgs) if sgs else 0) + UNPROMISED_MARGIN:
                                long_waits[2] += 1
                            if worst_wait is None or g > worst_wait["g"]:
                                dest = D["seq"][-1]
                                worst_wait = {"g": round(g), "sg": round(max(sgs)) if sgs else None, "t0": round(t0), "t1": round(t1),
                                              "toward": names.get(dest, dest), "dir": d}
                    long_waits[1] += sum(1 for a, b in zip(sch, sch[1:]) if b - a > LONG_WAIT and cov.between(a, b))

                def sched_gap(t):
                    i = bisect.bisect_right(allsch, t)
                    if 0 < i < len(allsch):
                        return allsch[i] - allsch[i - 1]
                    return None

                def sched_gap_over(t0, t1):
                    # the longest scheduled gap overlapping [t0, t1], so a change in frequency doesn't fake an incident
                    i = max(1, bisect.bisect_right(allsch, t0))
                    k = min(len(allsch) - 1, bisect.bisect_left(allsch, t1))
                    gs = [allsch[x] - allsch[x - 1] for x in range(i, k + 1)]
                    return max(gs) if gs else None
                # waits, hour by hour
                wo, ws = defaultdict(lambda: [0.0, 0.0]), defaultdict(lambda: [0.0, 0.0])
                for (t0, r0, s0), (t1, r1, s1) in zip(ob, ob[1:]):
                    g = t1 - t0
                    if g <= 0 or g > 3 * 3600 or not cov.between(t0, t1):
                        continue
                    h = int(t1 // 3600)
                    wo[h][0] += g * g; wo[h][1] += g
                    sg = sched_gap(t1)
                    if sg is None or sg > 3 * 3600:
                        continue
                    if eligible_bunch[d] and sg <= 20 * 60:
                        acc["bunch_den"] += 1
                        if g < max(60, .25 * sg):
                            acc["bunch_n"] += 1
                            bunches.append({"g": g, "sg": sg, "t0": t0, "t1": t1, "st": st, "d": d, "runs": [r0, r1]})
                    sgo = sched_gap_over(t0, t1) or sg
                    if sgo <= 20 * 60 and g >= 2 * sgo and g >= 10 * 60:
                        sg = sgo
                        gaps_found.append({"g": g, "sg": sg, "t0": t0, "t1": t1, "st": st, "d": d, "runs": [r0, r1]})
                for t0, t1 in zip(sch, sch[1:]):
                    g = t1 - t0
                    if 0 < g <= 3 * 3600 and cov.between(t0, t1):
                        h = int(t1 // 3600)
                        ws[h][0] += g * g; ws[h][1] += g
                for h, n in hs.items():
                    if n >= 2 and wo[h][1] > 0 and ws[h][1] > 0:
                        acc["ew_obs"] += n * wo[h][0] / (2 * wo[h][1])
                        acc["ew_sched"] += n * ws[h][0] / (2 * ws[h][1])
                        acc["ew_w"] += n

        # the longest wait of the day: one per stretch of track (neighbouring stations share the same gap)
        gaps_found.sort(key=lambda g: -(g["g"] - g["sg"]))
        worst, used = [], []
        for g in gaps_found:
            if any((g["runs"] == u["runs"] and g["d"] == u["d"]) or (abs(g["t1"] - u["t1"]) < 20 * 60 and g["d"] == u["d"] and g["st"] == u["st"]) for u in used):
                continue
            used.append(g); worst.append(g)
            if len(worst) >= 3:
                break
        bunches.sort(key=lambda b: (b["g"] / b["sg"], -b["sg"]))
        bunch_pick, used = [], []
        for b in bunches:
            if any(b["runs"] == u["runs"] or abs(b["t1"] - u["t1"]) < 30 * 60 for u in used):
                continue
            used.append(b); bunch_pick.append(b)
            if len(bunch_pick) >= 2:
                break

        line_out = {
            "sched_trips": S["trips"], "runs_seen": runs, "runs_delayed": delayed,
            **({"no_delays": 1} if CITY.get("no_delay_flag") else {}),     # the feed can't tell a late train (London)
            **{k: round(v, 1) if isinstance(v, float) else v for k, v in acc.items()},
            "bunch_eligible": any(eligible_bunch.values()),
            "ref_station": ref, "ref_name": names.get(ref, ref),
            "hours": {str(h): v for h, v in sorted(hours.items())},
            "by_hour": {str(h): v for h, v in sorted(by_hour.items())},
            "by_station": dict(by_station),
            # hours with any train in the timetable, whether or not we were recording (for the report card's hours row)
            "sched_hours": sorted({int(t // 3600) for D in dirs.values() for st, ts in D["events"].items()
                                   if st not in D.get("skip", ()) for t in ts if DAY0 <= t < DAY0 + 86400}),
            # the timetable's promise: the typical scheduled gap between trains in each direction at the busiest
            # station, 7am to 7pm. Shown next to the grade, never part of it.
            "sched_gap": sched_gap_day(dirs, ref),
            # the whole day at the busiest station, each direction: every scheduled train (and which ran) and every
            # train seen, for the full-day chart on the line page
            "day_strip": day_strip(dirs, seen, ref, names, cov, DAY0) if ref else [],
            "alerts": [],
            "work": [],                     # planned work the agency posted for this line (shown, never graded)
            # directions left out because the feed went silent on them (toward which station)
            "no_data_dirs": sorted(names.get(dirs[d]["seq"][-1], dirs[d]["seq"][-1]) for d in silent),
            # [seen, in the timetable, not promised by the timetable] waits over 15 min at the busiest station, and how many
            # directions they were counted in (the third number is graded, per direction per day)
            "long_waits": long_waits, "lw_dirs": lw_dirs,
            "worst_wait": worst_wait,       # the longest wait seen there, with the timetable's gap at that time (never graded)
        }
        day["lines"][lid] = line_out
        for kind, items in (("gap", worst), ("bunch", bunch_pick)):
            for g in items:
                lo, hi = g["t0"] - 2400, g["t1"] + 2400
                sch_w = [round(t) for t in dirs[g["d"]]["events"].get(g["st"], []) if lo <= t <= hi]
                seen_w = [[round(x[0]), x[1]] for x in sorted(seen[g["d"]].get(g["st"], [])) if lo <= x[0] <= hi]
                iid = f"{date.isoformat()}-{lid}-{kind}-{int(g['t1'])}"
                dest = dirs[g["d"]]["seq"][-1]
                day["incidents"].append({
                    "id": iid, "kind": kind, "line": lid, "station": g["st"], "station_name": names.get(g["st"], g["st"]),
                    "toward": names.get(dest, dest), "dir": g["d"], "gap_s": round(g["g"]), "sched_gap_s": round(g["sg"]),
                    "from": round(g["t0"]), "to": round(g["t1"]), "runs": g["runs"], "sched": sch_w, "seen": seen_w,
                    "covered": cov.between(lo, hi)})

    # ---- alerts ----
    alerts = _load(raw_path(root, cid, date, "alerts"))
    seen_ids = defaultdict(dict)
    work_ids = defaultdict(dict)
    for snap in alerts:
        for a in snap.get("alerts", []):
            if a.get("work"):
                for lid in a.get("lines", []):
                    w = work_ids[lid].setdefault(a.get("id"), {"id": a.get("id"), "headline": a.get("headline"), "impact": a.get("impact"),
                                                               **{k: a[k] for k in ("headline_ja", "impact_ja") if a.get(k)},
                                                               "seen": snap["t"] - base})
                    w["last"] = snap["t"] - base
            if not a.get("significant"):
                continue
            for lid in a.get("lines", []):
                if a.get("id") not in seen_ids[lid]:
                    seen_ids[lid][a.get("id")] = {"id": a.get("id"), "headline": a.get("headline"), "impact": a.get("impact"),
                                                  **{k: a[k] for k in ("headline_ja", "impact_ja") if a.get(k)},
                                                  "seen": snap["t"] - base, "last": snap["t"] - base}
                else:
                    seen_ids[lid][a.get("id")]["last"] = snap["t"] - base      # still posted at this poll
    for lid, m in seen_ids.items():
        if lid in day["lines"]:
            day["lines"][lid]["alerts"] = list(m.values())
    for lid, m in work_ids.items():
        if lid in day["lines"]:
            day["lines"][lid]["work"] = list(m.values())

    # ---- evidence: the raw Train Tracker records around each incident ----
    if keep_evidence:
        ev_dir = os.path.join(root, "incidents", cid)
        os.makedirs(ev_dir, exist_ok=True)
        for inc in day["incidents"]:
            lo, hi = inc["from"] - 600, inc["to"] + 600
            clip = []
            for s in good:
                sec = s["t"] - base
                if lo <= sec <= hi:
                    clip.append({"t": s["t"], "trains": [[rn, trdr, nxt, dest, dly, trip] for line, rn, trdr, nxt, dest, dly, trip in s["tr"] if line == inc["line"]]})
            json.dump({"incident": inc, "base": base, "snapshots": clip}, open(os.path.join(ev_dir, inc["id"] + ".json"), "w", encoding="utf-8"), separators=(",", ":"))
    return day


def save_day(day, root):
    p = os.path.join(root, "days", day["city"], day["date"] + ".json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(day, open(p, "w", encoding="utf-8"), indent=1)
    return p
