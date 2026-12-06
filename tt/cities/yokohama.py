"""Yokohama: Yokohama Municipal Subway (Blue and Green lines), from the Public Transportation Open Data Center
(ODPT), with the same developer key as Tokyo. Read with the shared ODPT reader (odpt.py).

The railway ids are looked up from ODPT (odpt:Railway) when the timetable is downloaded, and live trains are placed
on a line by the color in their railway id, so a renamed id doesn't silently drop a line.
"""
import os
import sys

from . import odpt
from .odpt import configured                    # noqa: F401

CITY = {
    "id": "yokohama", "slug": "yokohama", "name": "Yokohama", "system": "Yokohama Municipal Subway",
    "agency": "Yokohama City Transportation Bureau",
    "tz": "Asia/Tokyo", "service_day_start_h": 3, "direction_names_match": True,
    "line_word": "Line",
    "delay_label": "Late trips", "delay_what": "of trips more than 5 minutes behind their own timetable by their last station seen",
    "gtfs_url": None, "gtfs_refresh_days": 7,
    "attribution_label": "Yokohama data",
    "attribution": ("Be it further noted that all data touching upon the Yokohama Municipal Subway, Blue Line and Green Line alike, "
                   "including but not limited to train locations, timetables and service status, is obtained from the Public "
                   "Transportation Open Data Center (ODPT) and used under the Public Transportation Open Data Basic License. The data "
                   "comes from the operator and is not guaranteed to be accurate or complete. Please do not contact the operator about "
                   "anything shown here. The Site is not affiliated with or endorsed by the Yokohama City Transportation Bureau or ODPT, "
                   "uses line names and colors solely to identify services, and takes no position on whether blue or green is the "
                   "better color for a subway."),
    # the notice ODPT requires, word for word, shown on its own line under the paragraph above
    "attribution_notice_ja": "本サイトで利用している公共交通データは、公共交通オープンデータセンターにおいて提供されるものです。公共交通事業者により提供されたデータを元にしていますが、必ずしも正確・完全なものとは限りません。本サイトの表示内容について、公共交通事業者への直接の問合せは行わないでください。",
    "sources": [("ODPT developer site (Public Transportation Open Data Center)", "https://developer.odpt.org/"),
                ("ODPT catalog: Yokohama City Transportation Bureau", "https://ckan.odpt.org/en/organization/yokohama_municipal")],
    "how_seen": "Once a minute, ODPT reports every Yokohama Municipal Subway train in service: its train number, direction, the "
                "station it is at or the two it is between, and the delay the operator reports.",
    "run_word": "train",
    "agency_short": "Yokohama Municipal Subway", "agency_possessive": "Yokohama Municipal Subway's",
    "server_name": "ODPT", "feed_name": "ODPT", "schedule_name": "the Yokohama Municipal Subway timetables on ODPT",
    "delay_short": "of trips late",
    "schedule_note": "The Yokohama City Transportation Bureau publishes every train's timetable on ODPT, train by train. We download "
                     "it weekly and use the weekday or the weekend-and-holiday timetable for each day, following Japan's public "
                     "holidays and any special calendars.",
    "limits": "Each live train is matched to its own timetable by train number, so a rapid train is only counted at the stations "
              "it stops at. Lateness is measured against each train's own timetable, the same way as Tokyo and New York.",
    # Japanese site
    "agency_short_ja": "横浜市営地下鉄",
    "feed_name_ja": "ODPT",
    "schedule_name_ja": "ODPTで公開されている横浜市営地下鉄の時刻表",
    "delay_label_ja": "遅れた列車",
    "delay_what_ja": "最後に確認した駅で、自らの時刻表より5分以上遅れていた列車の割合",
    "delay_short_ja": "5分以上の遅れ",
    "how_seen_ja": "ODPTは1分ごとに、運行中のすべての横浜市営地下鉄の列車について、列車番号、方向、停車中の駅または走行中の駅間、"
                   "事業者が報告する遅れを返します。",
    "limits_ja": "走行中の列車は、列車番号でそれぞれの時刻表と照合します。そのため快速は停車駅でだけ数えます。"
                 "遅れは東京、ニューヨークと同じく、各列車自身の時刻表と比べて測っています。",
    "schedule_note_ja": "横浜市交通局は、全列車の時刻表を1本ずつODPTで公開しています。毎週ダウンロードし、日本の祝日や特別ダイヤに合わせて、"
                        "日ごとに平日ダイヤか土休日ダイヤを使います。",
}

LINES = [
    {"id": "blue",  "name": "Blue",  "local": "ブルーライン",   "color": "#2f8bff", "railways": ["YokohamaMunicipal.Blue"]},
    {"id": "green", "name": "Green", "local": "グリーンライン", "color": "#1fe07a", "railways": ["YokohamaMunicipal.Green"]},
]
for L in LINES:
    L["title"] = f"{L['name']} Line"
    L["gtfs"] = L["railways"]


class _ByRailway(dict):
    """railway id -> line: the known ids first, then by the color in the id ('YokohamaMunicipal.Blue')."""
    def get(self, rw, default=None):
        if rw in self:
            return self[rw]
        for L in LINES:
            if rw and L["name"].lower() in rw.lower():
                return L["id"]
        return default


BY_RAILWAY = _ByRailway({r: L["id"] for L in LINES for r in L["railways"]})
OPERATORS = ["YokohamaMunicipal"]
_me = sys.modules[__name__]


def fetch(cfg):
    return odpt.fetch(_me, cfg)


def fetch_alerts(cfg):
    return odpt.fetch_alerts(_me, cfg)


def download_schedule(cfg, path):
    """Look up the operator's railway ids first, so the timetables are asked for by the ids ODPT actually uses."""
    try:
        found = [odpt.short(r.get("owl:sameAs"), "Railway") for r in
                 odpt.get(cfg, "odpt:Railway", {"odpt:operator": f"odpt.Operator:{OPERATORS[0]}"}, timeout=60)]
        for L in LINES:
            ids = [rw for rw in found if rw and BY_RAILWAY.get(rw) == L["id"]]
            if ids:
                L["railways"] = ids
                BY_RAILWAY.update({rw: L["id"] for rw in ids})
    except Exception as e:
        print(f"yokohama: railway lookup failed, using the usual ids ({e})", flush=True)
    return odpt.download_schedule(_me, cfg, path)


def names_ja(root=None):
    """Station id -> Japanese name, from the stations in the downloaded timetable."""
    return odpt.stations_ja(os.path.join(root or "data", "gtfs", CITY["id"], "current.zip"))


def schedule_outdated(path):
    return odpt.schedule_outdated(path)


def load_schedule(src, date, assemble):
    return odpt.load_schedule(_me, src, date, assemble)


def trip_key(tid):
    return tid


def rt_key(trip):
    return trip

