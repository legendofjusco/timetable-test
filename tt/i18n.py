"""Languages. The site is built once per language: English at /transit/, Japanese at /transit/ja/.

Every visible string is written next to its translation at the place it's used, as tr("English", "日本語"),
so a translation never drifts away from its context. Anything without a translation falls back to English.
Station and line names stay in each city's own language; city names are translated here.
"""
LANG = "en"
LANGS = ("en", "ja")
YEN_PER_USD = 152          # the same average rate the Tokyo funding figures use (context.json "fx")

CITY_JA = {"chicago": "シカゴ", "newyork": "ニューヨーク", "tokyo": "東京", "washington": "ワシントンD.C.",
           "sanfrancisco": "サンフランシスコ", "boston": "ボストン", "sydney": "シドニー", "yokohama": "横浜", "london": "ロンドン", "atlanta": "アトランタ", "denver": "デンバー", "minneapolis": "ミネアポリス"}
PLACE_JA = {"New York": "ニューヨーク", "Washington DC": "ワシントンD.C.", "San Francisco": "サンフランシスコ", "Boston": "ボストン",
            "London": "ロンドン", "Paris": "パリ", "Prague": "プラハ", "Hamburg": "ハンブルク", "Tokyo": "東京", "Seoul": "ソウル",
            "Taipei": "台北", "Hong Kong": "香港", "Sydney": "シドニー", "Chicago": "シカゴ",
            "North America": "北米", "South America": "南米", "Denver": "デンバー", "Atlanta": "アトランタ", "MARTA rail": "MARTAの鉄道", "Minneapolis": "ミネアポリス", "METRO light rail": "METROライトレール", "Buenos Aires": "ブエノスアイレス",
            "RTD rail": "RTDの鉄道", "Subte": "スブテ（地下鉄）", "Europe": "ヨーロッパ", "Asia": "アジア", "Australia": "オーストラリア",
            "Subway": "地下鉄", "Metrorail": "メトロレール", "Underground": "地下鉄", "Métro": "メトロ", "Metro": "メトロ",
            "U-Bahn": "Uバーン", "Tokyo Metro + Toei": "東京メトロ・都営地下鉄", "Sydney Trains + Metro": "シドニー・トレインズ、メトロ",
            "MBTA subway": "MBTA地下鉄", "BART": "BART", "MTR": "MTR",
            "MTA Subway": "MTA地下鉄", "CTA 'L'": "CTAの「L」", "WMATA rail": "WMATAメトロレール",
            "Toei Subway": "都営地下鉄", "Yokohama Municipal Subway": "横浜市営地下鉄"}
WEEKDAY_JA = "月火水木金土日"


def set_lang(lang):
    global LANG
    LANG = lang


def ja():
    return LANG == "ja"


def tr(en, ja_text=None):
    """The English text, or its Japanese translation on the Japanese site."""
    return ja_text if LANG == "ja" and ja_text is not None else en


def place(name):
    """A city, region or system name from the Coming soon list."""
    return PLACE_JA.get(name, name) if LANG == "ja" else name


def city_name(C):
    return CITY_JA.get(C["id"], C["name"]) if LANG == "ja" else C["name"]


def field(C, key):
    """A city's descriptive text (how_seen, limits, ...) in the current language, from its key or key_ja."""
    return C.get(key + "_ja") or C[key] if LANG == "ja" else C[key]


def yen(usd):
    """'（約700円）' after a dollar figure on the Japanese site."""
    if LANG != "ja":
        return ""
    y = usd * YEN_PER_USD
    if y >= 1e8:
        return f"（約{y / 1e8:,.0f}億円）" if y >= 1e9 else f"（約{y / 1e8:.1f}億円）"
    if y >= 1e4:
        return f"（約{y / 1e4:,.0f}万円）"
    return f"（約{y:,.0f}円）"
