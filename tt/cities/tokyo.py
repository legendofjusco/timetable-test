"""Tokyo: Toei Subway (Asakusa, Mita, Shinjuku and Oedo lines), from the Public Transportation Open Data Center
(ODPT), which needs a free developer key. Read with the shared ODPT reader (odpt.py).

Tokyo Metro, the city's other subway, is not graded: on ODPT it publishes timetables, stations and service alerts,
but not where its trains are (its only live feed is alerts), so there is nothing to time. CITY["ungraded_note"]
says so on the Tokyo page. If Tokyo Metro ever publishes train positions, its lines can be added back here.
"""
import json
import os
import sys

from . import odpt
from .odpt import calendars_for, configured                    # noqa: F401  (calendars_for: the sample builder uses it)

CITY = {
    "id": "tokyo", "slug": "tokyo", "name": "Tokyo", "system": "Toei Subway",
    "agency": "Toei Subway (Bureau of Transportation, Tokyo Metropolitan Government)",
    "tz": "Asia/Tokyo", "service_day_start_h": 3, "direction_names_match": True,
    "line_word": "Line",
    "delay_label": "Late trips", "delay_what": "of trips more than 5 minutes behind their own timetable by their last station seen",
    "gtfs_url": None, "gtfs_refresh_days": 7,
    "attribution_label": "Tokyo data",
    "attribution": ("Know ye that all data herein concerning the Toei Subway of the Tokyo Metropolis, on the Asakusa, Mita, Shinjuku and Oedo "
                   "lines alike, including but not limited to train locations, timetables and service status, and every through train "
                   "that wanders onto Toei track from another railway, is obtained from the Public Transportation Open Data Center "
                   "(ODPT) and licensed by the Bureau of Transportation, Tokyo Metropolitan Government under Creative Commons "
                   "Attribution 4.0. The data comes from the operator and is not guaranteed to be accurate or complete. Please do not "
                   "contact the operator about anything shown here. The Site is not affiliated with or endorsed by Toei (Bureau of "
                   "Transportation, Tokyo Metropolitan Government), Tokyo Metro or ODPT, uses line names and colors solely to identify "
                   "services, and bows politely to all of the above."),
    # the notice ODPT requires, word for word, shown on its own line under the paragraph above
    "attribution_notice_ja": "本サイトで利用している公共交通データは、公共交通オープンデータセンターにおいて提供されるものです。公共交通事業者により提供されたデータを元にしていますが、必ずしも正確・完全なものとは限りません。本サイトの表示内容について、公共交通事業者への直接の問合せは行わないでください。",
    "sources": [("ODPT developer site (Public Transportation Open Data Center)", "https://developer.odpt.org/"),
                ("ODPT catalog: Toei train locations", "https://ckan.odpt.org/dataset/r_train_location-toei"),
                ("ODPT catalog: Tokyo Metro datasets (no train locations)", "https://ckan.odpt.org/organization/tokyometro")],
    "how_seen": "Once a minute, ODPT reports every Toei Subway train in service: its train number, direction, the station it is "
                "at or the two it is between, and the delay Toei reports. Trains that run through from other railways (Keisei, "
                "Keikyu, Tokyu, Sotetsu, Keio and others) are counted only on Toei track.",
    "run_word": "train",
    "agency_short": "Toei", "agency_possessive": "Toei's", "server_name": "ODPT", "feed_name": "ODPT",
    "schedule_name": "Toei's timetables on ODPT",
    "delay_short": "of trips late",
    "schedule_note": "Toei publishes every train's timetable on ODPT, train by train. We download it weekly and use the weekday or "
                     "the weekend-and-holiday timetable for each day, following Japan's public holidays and Toei's special calendars "
                     "(such as the New Year holidays).",
    "limits": "Each live train is matched to its own timetable by train number, so an express is only counted at the stations it "
              "stops at. A loop that passes the same station twice (Tochomae on the Oedo Line) leaves that station out. Lateness "
              "is measured against each train's own timetable, the same way as New York. Shirokane-takanawa and Shirokanedai on the "
              "Mita Line are left out, because Toei's feed stops reporting trains there, where the line runs on Tokyo Metro track. "
              "Tokyo Metro isn't graded, because it doesn't publish where its trains are.",
    # Toei's feed stops reporting Mita Line trains once they leave Toei track for Tokyo Metro's, south of Shirokane-takanawa
    "exclude_stations": ["Toei.Mita.ShirokaneTakanawa", "Toei.Mita.Shirokanedai"],
    "ungraded_note": "Tokyo Metro, the city's other subway (9 lines, including the Ginza, Marunouchi and Tozai), isn't graded. "
                     "It publishes its timetables and service alerts as open data, but not where its trains are, so there is "
                     "nothing to check its timetable against. If it starts publishing train positions, its lines will be added.",
    # Japanese site
    "agency_short_ja": '都営地下鉄',
    "feed_name_ja": 'ODPT',
    "schedule_name_ja": 'ODPTで公開されている都営地下鉄の時刻表',
    "delay_label_ja": '遅れた列車',
    "delay_what_ja": '最後に確認した駅で、自らの時刻表より5分以上遅れていた列車の割合',
    "delay_short_ja": '5分以上の遅れ',
    "how_seen_ja": 'ODPTは1分ごとに、運行中のすべての都営地下鉄の列車について、列車番号、方向、停車中の駅または走行中の駅間、'
                   '都営地下鉄が報告する遅れを返します。他社線（京成、京急、東急、相鉄、京王など）から直通してくる列車は、都営の線内でだけ数えます。',
    "limits_ja": '走行中の列車は、列車番号でそれぞれの時刻表と照合します。そのため急行は停車駅でだけ数えます。同じ駅を2回通る環状運転'
                 '（大江戸線の都庁前）では、その駅を除いています。遅れはニューヨークと同じく、各列車自身の時刻表と比べて測っています。'
                 '三田線の白金高輪と白金台は、東京メトロの線路に入るため都営のデータで列車が報告されなくなる区間なので、除いています。'
                 '東京メトロは列車の位置を公開していないため、評価していません。',
    "schedule_note_ja": '都営地下鉄は、全列車の時刻表を1本ずつODPTで公開しています。毎週ダウンロードし、日本の祝日や都営地下鉄の特別ダイヤ'
                        '（年末年始など）に合わせて、日ごとに平日ダイヤか土休日ダイヤを使います。',
    "ungraded_note_ja": '東京のもう一つの地下鉄、東京メトロ（銀座線、丸ノ内線、東西線など9路線）は評価していません。時刻表や運行情報は'
                        'オープンデータとして公開していますが、列車の位置を公開していないため、時刻表と照らし合わせることができません。'
                        '列車の位置が公開されれば、路線を追加します。',
}

# Neon versions of the official line colors. Toei line symbols are not used.
LINES = [
    {"id": "asakusa",  "name": "Asakusa",  "local": "浅草線",   "color": "#ff5c7c", "railways": ["Toei.Asakusa"],  "title": "Toei Asakusa Line"},
    {"id": "mita",     "name": "Mita",     "local": "三田線",   "color": "#3d8bff", "railways": ["Toei.Mita"],     "title": "Toei Mita Line"},
    {"id": "shinjuku", "name": "Shinjuku", "local": "新宿線",   "color": "#c8e02a", "railways": ["Toei.Shinjuku"], "title": "Toei Shinjuku Line"},
    {"id": "oedo",     "name": "Oedo",     "local": "大江戸線", "color": "#ff2d8a", "railways": ["Toei.Oedo"],     "title": "Toei Oedo Line"},
]
for L in LINES:
    L["gtfs"] = L["railways"]                 # what the sample builder labels routes with
BY_RAILWAY = {r: L["id"] for L in LINES for r in L["railways"]}
OPERATORS = ["Toei"]
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_me = sys.modules[__name__]

# the names the sample builder uses
_short, _secs, _direction = odpt.short, odpt.secs, odpt.direction


def fetch(cfg):
    return odpt.fetch(_me, cfg)


def fetch_alerts(cfg):
    return odpt.fetch_alerts(_me, cfg)


def download_schedule(cfg, path):
    return odpt.download_schedule(_me, cfg, path)


def _bundled():
    return json.load(open(os.path.join(HERE, "data", "tokyo_stations.json"), encoding="utf-8"))


def names_ja(root=None):
    """Station id -> Japanese name, for the Japanese site."""
    return {sid: ja for rw in _bundled().values() for sid, en, ja, lat, lon in rw["stations"]}


def schedule_outdated(path):
    return odpt.schedule_outdated(path)


def load_schedule(src, date, assemble):
    return odpt.load_schedule(_me, src, date, assemble, _bundled())


def trip_key(tid):
    return tid                              # 'Toei.Asakusa:1234T' both in the timetable and live


def rt_key(trip):
    return trip
