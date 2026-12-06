"""Timetable Test command line.

  python3 -m tt collect                 run the collector for every enabled city (every minute, forever)
  python3 -m tt score [CITY] [DATE]     score a service day (default: every enabled city, yesterday)
  python3 -m tt build                   rebuild the site from the scored days
  python3 -m tt nightly                 for each city: refresh the schedule if due, score yesterday; then rebuild and deploy
  python3 -m tt sample [CITY ...]       SAMPLE DATA: make up two weeks, score them and build a preview site
  python3 -m tt check [CITY ...]        test your keys: ask each city's feeds once and print what came back
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

from .cities import CITIES, ORDER

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def cfg():
    p = os.path.join(ROOT, "config.json")
    if not os.path.exists(p):
        p = os.path.join(ROOT, "config.example.json")
    return json.load(open(p, encoding="utf-8"))


def data_root(c):
    return os.path.join(ROOT, c.get("data_dir", "data"))


def gtfs_path(c, cid):
    return os.path.join(data_root(c), "gtfs", cid, "current.zip")


def refresh_gtfs(c, cid):
    """Download the city's schedule when it's older than the city's refresh interval. Each download is
    also kept under its date, so a day can always be re-scored against the schedule that was in force."""
    city = CITIES[cid]
    p = gtfs_path(c, cid)
    fresh = os.path.exists(p) and time.time() - os.path.getmtime(p) < city.CITY["gtfs_refresh_days"] * 86400 - 600
    if fresh and not (hasattr(city, "schedule_outdated") and city.schedule_outdated(p)):
        return p
    print(f"{cid}: downloading the timetable", flush=True)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if hasattr(city, "download_schedule"):         # agencies that publish their own format, not GTFS (Tokyo)
        city.download_schedule(c["cities"].get(cid, {}), p)
    else:
        url = c["cities"].get(cid, {}).get("gtfs_url") or city.CITY["gtfs_url"]
        tmp = p + ".part"
        req = urllib.request.Request(url, headers={"User-Agent": "timetable-test (neon-avocado.com/transit)"})
        with urllib.request.urlopen(req, timeout=600) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        os.replace(tmp, p)
    keep_copy(city, p)
    return p


def keep_copy(city, p):
    """Keep a dated copy of a newly downloaded timetable, so any past day can be re-scored against the timetable in
    force. Copies are kept forever, but only when the timetable actually changed, and trimmed to the lines we grade."""
    from .gtfs import content_hash, trim
    d = os.path.dirname(p)
    cand = os.path.join(d, ".candidate.zip")
    if hasattr(city, "load_schedule"):              # not GTFS (Tokyo): already only our lines
        shutil.copy2(p, cand)
    else:
        trim(p, cand, [r for L in city.LINES for r in L["gtfs"]])
    kept = sorted(f for f in os.listdir(d) if f[:2] == "20" and f.endswith(".zip"))
    if kept and content_hash(os.path.join(d, kept[-1])) == content_hash(cand):
        os.remove(cand)                             # same timetable as the last copy
    else:
        os.replace(cand, os.path.join(d, f"{datetime.date.today().isoformat()}.zip"))


def schedule_for(c, cid, date):
    """The timetable to score a day against: the one that was in force that day, so a day scored again later is still
    held to the timetable riders had then, not a newer one.
    Every downloaded timetable is kept under the date it was downloaded (when it changed), so that's the newest copy
    downloaded by the morning after the day (the nightly run downloads before it scores) that has trips that day.
    If no kept copy has trips that day, the current one.
    For cities whose published timetable only covers today onwards (Sydney): the kept copy with the most trips running
    that day, preferring the newest on a tie."""
    p = gtfs_path(c, cid)
    if hasattr(CITIES[cid], "load_schedule") or not os.path.exists(p):
        return p
    from .gtfs import active_trip_count
    d = os.path.dirname(p)
    kept = sorted((f for f in os.listdir(d) if f[:2] == "20" and f.endswith(".zip")), reverse=True)[:10]
    if not CITIES[cid].CITY.get("schedule_rolls"):
        by = (date + datetime.timedelta(days=1)).isoformat()
        for f in kept:
            if f[:10] <= by and active_trip_count(os.path.join(d, f), date):
                if not active_trip_count(p, date):
                    print(f"{cid}: the current timetable has no trains on {date}, using the copy kept on {f[:10]}", flush=True)
                return os.path.join(d, f)
        if not active_trip_count(p, date):
            print(f"{cid}: no timetable has trips on {date}", flush=True)
        return p
    best, most = p, active_trip_count(p, date)
    for f in kept:
        n = active_trip_count(os.path.join(d, f), date)
        if n > most:
            best, most = os.path.join(d, f), n
    return best


def score(c, cid, date, gtfs=None, keep_evidence=True):
    from .gtfs import load_schedule
    from .score import save_day, score_day
    city, root = CITIES[cid], data_root(c)
    sched = load_schedule(gtfs or schedule_for(c, cid, date), date, city, os.path.join(root, "schedule-cache"))
    return save_day(score_day(city, date, sched, root, keep_evidence), root)


def build(c, sample=False):
    from .build import build_site
    out = build_site(data_root(c), os.path.join(ROOT, c.get("site", {}).get("out_dir", "site")), c, sample=sample)
    if not sample:
        build_art(c)
    return out


def build_art(c):
    """Timetable files for the neon 'L' map (neon-avocado.com/neon-l/), from the Chicago schedule we already download."""
    g = gtfs_path(c, "chicago")
    if os.path.exists(g):
        from . import artmap
        try:
            artmap.write(g, CITIES["chicago"], os.path.join(ROOT, "site-art", "neon-l"))
        except Exception as e:
            print(f"neon 'L' timetable failed: {e}", flush=True)


def deploy(c):
    cmd = c.get("deploy", {}).get("command", "")
    if cmd and not cmd.startswith("PASTE"):
        subprocess.run(cmd, shell=True, cwd=ROOT, check=False)


def tidy(c):
    """Nightly housekeeping. Timetable copies and raw feed records are never deleted: together they let any past
    day be re-scored. Cached copies of a day's timetable are dropped after two weeks. Warns when the disk is filling up."""
    root, now = data_root(c), time.time()
    from .gtfs import CACHE_VERSION
    cache = os.path.join(root, "schedule-cache")
    if os.path.isdir(cache):
        for f in os.listdir(cache):
            fp = os.path.join(cache, f)
            if not f.endswith(f"-v{CACHE_VERSION}.json") or now - os.path.getmtime(fp) > 14 * 86400:
                os.remove(fp)
    du = shutil.disk_usage(root)
    used = du.used / du.total
    if used > 0.8:
        print(f"WARNING: the disk is {used:.0%} full ({du.free / 1e9:.1f} GB left). Time to resize the server "
              f"or move old raw files elsewhere.", flush=True)
        from .collect import ping
        ping(c.get("alerts", {}).get("healthcheck_url", ""), "/fail")


def yesterday(cid):
    from .collect import service_date
    return service_date(time.time(), CITIES[cid]) - datetime.timedelta(days=1)


def _no_schedule(path):
    """True when a scored day found no scheduled trips on any line (scored against a timetable that didn't cover it)."""
    try:
        return not any(L.get("sched_trips") for L in json.load(open(path, encoding="utf-8")).get("lines", {}).values())
    except (OSError, ValueError):
        return False


def _old_version(path, cid):
    """True when a day was scored before this city's scoring last changed (CITY["score_version"])."""
    try:
        from .score import score_version
        return json.load(open(path, encoding="utf-8")).get("score_version", 0) < score_version(CITIES[cid].CITY)
    except (OSError, ValueError):
        return False


def _has_strips(path):
    try:
        return json.load(open(path, encoding="utf-8")).get("strips") == 1
    except (OSError, ValueError):
        return True


def to_score(c, cid, max_back=10):
    """Every finished day with collected data that hasn't been scored yet, oldest first, plus yesterday (re-scored
    if it's already there). Catches up after a missed night, and never scores a day the collector didn't record."""
    from .collect import raw_path
    root, last = data_root(c), yesterday(cid)
    out = []
    for k in range(max_back, -1, -1):
        d = last - datetime.timedelta(days=k)
        if not os.path.exists(raw_path(root, cid, d)):
            continue
        f = os.path.join(root, "days", cid, d.isoformat() + ".json")
        if d == last or not os.path.exists(f) or (k <= 8 and (not _has_strips(f) or _no_schedule(f) or _old_version(f, cid))):
            out.append(d)                          # (and once, the last week's days scored before the full-day chart)
    return out


def main(argv):
    c = cfg()
    cmd = argv[1] if len(argv) > 1 else "help"
    if cmd == "collect":
        from .collect import run
        run(c, data_root(c))
    elif cmd == "score":
        from .collect import enabled
        args = argv[2:]
        cids = [a for a in args if a in CITIES] or enabled(c)
        dates = [datetime.date.fromisoformat(a) for a in args if a not in CITIES]
        for cid in cids:
            for d in dates or [yesterday(cid)]:
                print(cid, score(c, cid, d))
    elif cmd == "build":
        print(build(c))
    elif cmd == "nightly":
        from .collect import enabled
        for cid in enabled(c):
            try:
                refresh_gtfs(c, cid)
            except Exception as e:
                print(f"{cid}: schedule download failed, using the last one ({e})", flush=True)
            for d in to_score(c, cid):
                try:
                    print(f"{cid}: scoring {d}", flush=True)
                    score(c, cid, d)
                except Exception as e:
                    print(f"{cid}: scoring {d} failed: {e}", flush=True)
        try:
            tidy(c)
        except Exception as e:
            print(f"housekeeping failed: {e}", flush=True)
        print("building the site", flush=True)
        build(c)
        print("publishing", flush=True)
        deploy(c)
        print("done", flush=True)
    elif cmd == "check":
        from collections import Counter
        from .collect import service_date
        cids = [a for a in argv[2:] if a in CITIES] or [cid for cid, v in c.get("cities", {}).items() if v.get("enabled") and cid in CITIES]
        for cid in cids:
            city, ccfg = CITIES[cid], c["cities"].get(cid, {})
            print(f"\n== {city.CITY['name']} ==")
            if not city.configured(ccfg):
                print("  not set up: config.json still has a placeholder for this city"); continue
            try:
                trains = city.fetch(ccfg)
                per = Counter(t[0] for t in trains)
                print(f"  live trains: {len(trains)}  " + "  ".join(f"{k}:{v}" for k, v in sorted(per.items())))
                if trains:
                    print(f"  example: {trains[0]}")
            except Exception as e:
                print(f"  live feed FAILED: {e}")
            try:
                al = city.fetch_alerts(ccfg)
                print(f"  alerts: {len(al)} posted, {sum(1 for a in al if a.get('significant'))} significant")
            except Exception as e:
                print(f"  alerts FAILED: {e}")
            try:
                g = refresh_gtfs(c, cid)
                from .gtfs import load_schedule
                sch = load_schedule(g, service_date(time.time(), city), city)
                print(f"  schedule: {sum(L['trips'] for L in sch['lines'].values())} trips today on {len(sch['lines'])} lines")
            except Exception as e:
                print(f"  schedule FAILED: {e}")
    elif cmd == "sample":
        from . import sample
        from .sample import PROFILES
        cids = [a for a in argv[2:] if a in CITIES] or [c for c in ORDER if c in PROFILES]
        c = dict(c, data_dir="sample-data")
        root = data_root(c)
        shutil.rmtree(root, ignore_errors=True)
        for cid in cids:
            city = CITIES[cid]
            end = yesterday(cid)
            days = [end - datetime.timedelta(days=i) for i in range(13, -1, -1)]
            prof = sample.PROFILES[cid]()
            g = gtfs_path(c, cid)
            os.makedirs(os.path.dirname(g), exist_ok=True)
            make = sample.build_odpt if hasattr(city, "load_schedule") else sample.build_gtfs
            make(g, city, prof, days[0] - datetime.timedelta(days=7), days[-1] + datetime.timedelta(days=30))
            sample.simulate(root, city, prof, g, days)
            for d in days:
                t = time.time()
                score(c, cid, d, g)
                print(f"scored {cid} {d} in {time.time() - t:.1f} s", flush=True)
        print(build(c, sample=True))
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv)
