"""The collector: every minute, ask each city's live feed where every train is, and save the answer.

Snapshots go to data/raw/<city>/YYYY-MM-DD.jsonl.gz, one line per minute, grouped by service day
(3:00 am to 3:00 am local). Everything else (scores, receipts, the site) is worked out later from these
files, so any number on the site can be recomputed from what the agency actually said.

Each train is saved as [line, run or train id, direction, next station, destination, delayed 0/1, trip id].
"""
import datetime
import gzip
import json
import os
import threading
import time
import urllib.request
from zoneinfo import ZoneInfo

from .cities import CITIES


def service_date(ts, city):
    d = datetime.datetime.fromtimestamp(ts, ZoneInfo(city.CITY["tz"]))
    if d.hour < city.CITY["service_day_start_h"]:
        d -= datetime.timedelta(days=1)
    return d.date()


def raw_path(root, cid, date, kind="positions"):
    name = f"{date.isoformat()}.jsonl.gz" if kind == "positions" else f"{kind}-{date.isoformat()}.jsonl.gz"
    return os.path.join(root, "raw", cid, name)


_lock = threading.Lock()


def append(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _lock, gzip.open(path, "at", encoding="utf-8") as f:
        f.write(json.dumps(obj, separators=(",", ":")) + "\n")


def ping(url, suffix=""):
    if url and not url.startswith("PASTE"):
        try:
            urllib.request.urlopen(url + suffix, timeout=10).read()
        except Exception:
            pass


def enabled(cfg):
    out = []
    for cid, c in cfg.get("cities", {}).items():
        if c.get("enabled") and cid in CITIES:
            if CITIES[cid].configured(c):
                out.append(cid)
            else:
                print(f"{cid}: skipped, its settings in config.json still have placeholders", flush=True)
    return out


def _poll_city(cid, ccfg, root, t0, state):
    city = CITIES[cid]
    day = service_date(t0, city)
    try:
        trains = city.fetch(dict(ccfg, _root=root))         # _root: for cities that look things up in their timetable (BART)
        append(raw_path(root, cid, day), {"t": round(t0), "tr": trains})
        state["ok"] += 1
    except Exception as e:
        append(raw_path(root, cid, day), {"t": round(t0), "err": str(e)[:300]})
        state["fail"] += 1
    if t0 - state.get(cid + ":alerts", 0) >= 600:
        try:
            append(raw_path(root, cid, day, "alerts"), {"t": round(t0), "alerts": city.fetch_alerts(ccfg)})
            state[cid + ":alerts"] = t0
        except Exception:
            pass


def run(cfg, root):
    cities = enabled(cfg)
    if not cities:
        raise SystemExit("No city is enabled and set up in config.json.")
    hc = cfg.get("alerts", {}).get("healthcheck_url", "")
    every = cfg.get("collector", {}).get("poll_seconds", 60)
    state = {"ok": 0, "fail": 0}
    print(f"Collecting {', '.join(cities)} every {every} s. Ctrl+C to stop.", flush=True)
    while True:
        t0 = time.time()
        state["ok"] = state["fail"] = 0
        threads = [threading.Thread(target=_poll_city, args=(cid, cfg["cities"][cid], root, t0, state)) for cid in cities]
        for th in threads:
            th.start()
        for th in threads:
            th.join(timeout=max(5, every - 5))
        ping(hc, "" if state["fail"] == 0 else "/fail")
        time.sleep(max(1, every - (time.time() - t0)))
