"""The report card: the same rows for every city, side by side, so readers can see the conditions behind a grade.

Three groups of rows:
  - from our data this week: when and where service fell short, what the agency blamed, and how much it never explained
  - background: age and rebuilds, hours, shared track, signals, slow zones (tt/data/context.json, every value sourced)
  - funding: fares, costs and capital spending per ride (same file, converted to US dollars)

A figure an agency doesn't publish shows as "Not published", never as zero.
"""
import html
import json
import os
import re
from collections import Counter

from . import i18n
from .i18n import tr

HERE = os.path.dirname(os.path.abspath(__file__))
CONTEXT = json.load(open(os.path.join(HERE, "data", "context.json"), encoding="utf-8"))

BANDS = [("Early morning", 3, 6), ("Morning rush", 6, 10), ("Midday", 10, 15), ("Evening rush", 15, 19), ("Evening", 19, 24), ("Late night", 24, 27)]

# alert causes, matched against the alert's headline and impact (English and Japanese)
CAUSES = [
    ("Another railway", r"東急線内|東武線内|西武線内|小田急線内|京王線内|京急線内|京成線内|JR線内|相互直通|直通運転|他社線|線内での"),
    ("Signals", r"signal|switch problem|信号|ポイント"),
    ("Train or track equipment", r"mechanical|disabled train|equipment|track (?:condition|problem|repair)|broken rail|power|electrical|車両(?:の)?(?:点検|故障|不具合)|架線|停電|故障|設備|線路(?:の)?(?:点検|故障)"),
    ("Medical or injury", r"medical|sick|injur|person struck|struck by a train|customer|人身|急病|お客様の救護|救護"),
    ("Police or trespass", r"police|nypd|unauthorized|trespass|警察|線路内立ち入り|線路内人立ち入り|不審物"),
    ("Weather", r"\bweather|\bsnow|\brain\b|\brainy|\bwind\b|\bwinds\b|\bflood|\bheat\b|\bice\b|\bicy\b|雨|強風|雪|台風|地震|落雷"),
    ("Crowding", r"\bcrowd|混雑"),
]


BANDS_JA = {"Early morning": "早朝", "Morning rush": "朝ラッシュ", "Midday": "日中", "Evening rush": "夕ラッシュ", "Evening": "夜", "Late night": "深夜"}
CAUSES_JA = {"Another railway": "他社線", "Signals": "信号", "Train or track equipment": "車両・線路設備", "Medical or injury": "急病人・負傷者",
             "Police or trespass": "警察対応", "Weather": "天候", "Crowding": "混雑", "No cause given": "原因の記載なし"}
IMPACT_JA = {"no service": "運休", "reduced service": "減便", "significant delays": "大幅な遅れ", "major delays": "大幅な遅れ", "delays": "遅延",
             "minor delays": "軽度の遅れ", "detour": "迂回運転", "modified service": "運行変更", "service disruption": "運行障害",
             "service suspended": "運転見合わせ", "suspended": "運転見合わせ", "reroute": "経路変更", "single tracking": "単線運転", "other": "その他"}


def band(name):
    return BANDS_JA.get(name, name) if i18n.ja() else name


def cause(name):
    return CAUSES_JA.get(name, name) if i18n.ja() else name


def impact(name):
    """An alert's effect (from the agency's feed) in the page's language."""
    return IMPACT_JA.get((name or "").strip().lower(), name) if i18n.ja() else name


def _v(r, key):
    """A context.json field in the page's language: key_ja on the Japanese site when there is one."""
    return r.get(key + "_ja") or r.get(key) if i18n.ja() else r.get(key)


def esc(x):
    return html.escape(str(x), quote=True)


def cause_of(alert):
    text = f"{alert.get('headline') or ''} {alert.get('impact') or ''}"
    for name, rx in CAUSES:
        if re.search(rx, text, re.I):
            return name
    return "No cause given"


def timetable_changes(root, city, week):
    """When the published timetable changed during the week, from the dated copies the server keeps (one each time a
    download differs from the last, counting only the lines we grade). None until there's a copy from before the week,
    since the first download isn't a change."""
    d = os.path.join(root, "gtfs", city.CITY["id"])
    try:
        kept = sorted(f[:10] for f in os.listdir(d) if f[:2] == "20" and f.endswith(".zip"))
    except OSError:
        return None
    if not week or not kept:
        return None
    first, last = week[0]["date"], week[-1]["date"]
    if kept[0] >= first:
        return {"since": kept[0]}                   # tracking started during the week
    return {"dates": [k for k in kept if first <= k <= last]}


def _every(days):
    if days <= 1:
        return tr("every day", "毎日")
    if days == 7:
        return tr("every week", "毎週")
    return tr(f"every {days} days", f"{days}日ごとに")


def _sum_hours(week, lids):
    by = {}
    for d in week:
        for lid in lids:
            for h, (s, r) in d["lines"].get(lid, {}).get("by_hour", {}).items():
                a = by.setdefault(int(h), [0, 0]); a[0] += s; a[1] += r
    return by


def computed(city, week, lid=None):
    """The rows worked out from our own data for one city (or one line of it)."""
    lids = [lid] if lid else [L["id"] for L in city.LINES]
    by_id = {L["id"]: L for L in city.LINES}
    names = {}
    for d in week:
        names.update(d.get("names", {}))
    minimum = 30 if lid else 100

    # when: share of trains that ran, by time of day
    hours = _sum_hours(week, lids)
    bands = []
    for name, a, b in BANDS:
        s = sum(hours.get(h, [0, 0])[0] for h in range(a, b)); r = sum(hours.get(h, [0, 0])[1] for h in range(a, b))
        bands.append((name, s, r))
    graded = [(n, s, r) for n, s, r in bands if s >= minimum]
    weakest = min(graded, key=lambda x: x[2] / x[1]) if graded else None

    # where: the station with the lowest share of trains that ran
    st = {}
    for d in week:
        for l in lids:
            for k, (s, r) in d["lines"].get(l, {}).get("by_station", {}).items():
                a = st.setdefault((l, k), [0, 0]); a[0] += s; a[1] += r
    cand = [(k, v) for k, v in st.items() if v[0] >= minimum]
    worst = min(cand, key=lambda kv: kv[1][1] / kv[1][0]) if cand else None

    # what the agency blamed, and what it never explained
    causes = Counter()
    missing = unexplained = 0
    for d in week:
        for l in lids:
            L = d["lines"].get(l)
            if not L:
                continue
            al = L.get("alerts", [])
            for a in al:
                causes[cause_of(a)] += 1
            windows = [(a["seen"] - 1800, a.get("last", a["seen"]) + 1800) for a in al]
            for h, (s, r) in L.get("by_hour", {}).items():
                m = s - r
                if m <= 0:
                    continue
                h0, h1 = int(h) * 3600, int(h) * 3600 + 3600
                missing += m
                if not any(a < h1 and b > h0 for a, b in windows):
                    unexplained += m

    # hours: from the timetable itself
    full, closures, counted = 0, [], 0
    for l in lids:
        cover = []
        for d in week:
            L = d["lines"].get(l, {})
            if "sched_hours" in L:
                hs = set(L["sched_hours"])
            elif d.get("completeness", 0) >= .95:        # older day files: only a fully recorded day tells the hours
                hs = {int(h) for h, (s, r) in L.get("by_hour", {}).items() if s > 0}
            else:
                hs = set()
            if hs:
                cover.append(len(hs & set(range(3, 27))))
        if not cover:
            continue
        counted += 1
        if max(cover) >= 24:
            full += 1
        else:
            closures.append(24 - max(cover))
    # on time to the exact timetable (days scored since this was added)
    on_n = on_d = 0
    for d in week:
        for l in lids:
            L = d["lines"].get(l, {})
            if "ontime_n" in L:
                on_n += L["ontime_n"]; on_d += L["del_den"]
    return {"bands": bands, "weakest": weakest, "ontime": (on_n, on_d) if on_d else None,
            "worst": (by_id[worst[0][0]].get("local") if i18n.ja() and by_id[worst[0][0]].get("local") else by_id[worst[0][0]]["title"], names.get(worst[0][1], worst[0][1]), worst[1][1] / worst[1][0]) if worst else None,
            "causes": causes, "missing": missing, "unexplained": unexplained,
            "hours": (full, counted, max(closures) if closures else 0)}


# ---------------------------------------------------------------- formatting
def _day(iso):
    """'Oct 14', or '10月14日' on the Japanese site."""
    import datetime
    d = datetime.date.fromisoformat(iso)
    return f"{d.month}月{d.day}日" if i18n.ja() else f"{d:%b} {d.day}"


def _pct(x, nd=1):
    return f"{x * 100:.{nd}f}%"


def _money(x):
    if i18n.ja():
        return (f"{x / 1e8:,.1f}億ドル" if x >= 1e8 else f"{x / 1e4:,.0f}万ドル") + i18n.yen(x)
    if x >= 1e9:
        return f"${x / 1e9:.1f} billion"
    if x >= 1e6:
        return f"${x / 1e6:.0f} million"
    return f"${x:,.2f}"


def _usd(x):
    """'$1.29', or '1.29ドル（約196円）' on the Japanese site."""
    return f"{x:,.2f}ドル{i18n.yen(x)}" if i18n.ja() else f"${x:,.2f}"


# terms explained on hover (or tap, on phones)
GLOSSARY = {"CBTC": ("Communications-based train control: computer-controlled signals that track each train's exact position, "
                     "so trains can safely run closer together.",
                     "無線式列車制御（CBTC）：各列車の正確な位置をコンピューターで把握する信号方式。列車の間隔をより安全に詰められます。")}


def gloss(text):
    """Escape text and mark up any glossary term so it explains itself on hover or tap."""
    out = esc(text)
    for term, meaning in GLOSSARY.items():
        out = re.sub(rf"(?<![A-Za-z]){re.escape(term)}(?![A-Za-z])",
                     f'<abbr class="gloss" tabindex="0" data-tip="{esc(tr(*meaning))}">{term}</abbr>', out)
    return out


def _cell(value, detail="", sources=(), status="value"):
    cls = {"not_published": "np", "none": "zero"}.get(status, "")
    v = f'<span class="np-badge">{tr("Not published", "公表なし")}</span>' if status == "not_published" else f'<b>{gloss(value)}</b>'
    src = " ".join(f'<a href="{esc(u)}" title="{esc(t)}">{tr("source", "出典")}{"" if len(sources) == 1 else " " + str(i + 1)}</a>' for i, (t, u) in enumerate(sources))
    return f'<td class="{cls}">{v}{f"<span class=d>{gloss(detail)}</span>" if detail else ""}{f"<span class=s>{src}</span>" if src else ""}</td>'


def funding(cid):
    F = CONTEXT["cities"].get(cid, {}).get("funding")
    if not F:
        return None
    if F.get("parts"):
        tot = {k: sum(p[k] for p in F["parts"].values()) for k in ("fares", "operating", "trips", "capital")}
        F = dict(F, **tot)
    fx = CONTEXT["fx"].get(F["currency"], 1) if F["currency"] != "USD" else 1
    usd = lambda v: v / fx
    cap = F.get("capital")                     # None: no comparable published figure (Sydney Trains)
    return {"cover": F["fares"] / F["operating"], "cost": usd(F["operating"]) / F["trips"],
            "subsidy": usd(F["operating"] - F["fares"]) / F["trips"], "capital": None if cap is None else usd(cap),
            "capital_ride": None if cap is None else usd(cap) / F["trips"], "trips": F["trips"], "F": F}


def rows_for(city, comp):
    """One column of the report card."""
    cid = city.CITY["id"]
    C = CONTEXT["cities"].get(cid, {})
    out, num = {}, {}                  # num: the figure behind each cell, for the comparison bars
    w = comp["weakest"]
    out["when"] = (_cell(band(w[0]), tr(f"{_pct(w[2] / w[1])} of trains ran", f"運行率 {_pct(w[2] / w[1])}")) if w
                   else _cell("", status="not_published"))
    if w:
        num["when"] = w[2] / w[1]
    wo = comp["worst"]
    out["where"] = _cell(wo[1], tr(f"{wo[0]}, {_pct(wo[2])} ran", f"{wo[0]}、運行率 {_pct(wo[2])}")) if wo else _cell("–")
    if wo:
        num["where"] = wo[2]
    n = sum(comp["causes"].values())
    if n:
        top = comp["causes"].most_common(3)
        rest = "".join(tr(f" · {cause(k)} {v}", f"・{cause(k)} {v}件") for k, v in top[1:])
        out["blamed"] = _cell(cause(top[0][0]), tr(f"{top[0][1]} of {n} alert{'s' if n != 1 else ''}{rest}", f"運行情報{n}件中{top[0][1]}件{rest}"))
    else:
        out["blamed"] = _cell(tr("No significant alerts", "重大な運行情報なし"), status="none")
    out["unexplained"] = (_cell(_pct(comp["unexplained"] / comp["missing"], 0),
                                tr(f"of {comp['missing']:,} missing station stops had no alert posted",
                                   f"走らなかった停車{comp['missing']:,}回のうち、運行情報が出ていなかった割合"))
                          if comp["missing"] else _cell(tr("None missing", "欠けた列車なし"), status="none"))
    if comp["missing"]:
        num["unexplained"] = comp["unexplained"] / comp["missing"]
    ot = comp.get("ontime")
    if ot:
        out["ontime"] = _cell(_pct(ot[0] / ot[1], 0),
                              tr(f"of {ot[1]:,} scheduled station stops had a train within 1 minute early to 5 minutes late of its exact scheduled time",
                                 f"予定停車{ot[1]:,}回のうち、時刻表の時刻の1分前から5分後までに列車が来た割合"))
        num["ontime"] = ot[0] / ot[1]
    else:
        out["ontime"] = _cell("–", tr("Not measured yet", "未計測"))
    full, counted, gap = comp["hours"]
    if not counted:
        out["hours"] = _cell("–", tr("Not enough timetable data yet", "時刻表のデータがまだ足りません"))
    elif full == counted:
        out["hours"] = _cell(tr("24 hours", "24時間"), tr("Every line runs all night, from the timetable", "時刻表上、全路線が終夜運行"))
    elif full:
        out["hours"] = _cell(tr(f"24 hours on {full} of {counted} lines", f"{counted}路線中{full}路線が24時間"),
                             tr(f"The rest don't run all night. The longest daily break is about {gap} hours. From the timetable.",
                                f"ほかの路線は終夜運行なし。1日の運休時間は最長で約{gap}時間（時刻表より）。"))
    else:
        out["hours"] = _cell(tr("Closes overnight", "夜間は運休"), tr(f"No trains for about {gap} hours a night, from the timetable",
                                                                  f"時刻表上、毎晩約{gap}時間は列車なし"))
    ch = comp.get("changes")
    every = _every(city.CITY.get("gtfs_refresh_days", 1))
    if ch is None:
        out["changes"] = _cell("–", tr("Not tracked yet", "まだ記録していません"))
    elif "since" in ch:
        out["changes"] = _cell("–", tr(f"Tracking started {_day(ch['since'])}. We check the published timetable {every}.",
                                       f"{_day(ch['since'])}から記録を開始。公表されている時刻表を{every}確認しています。"))
    else:
        n = len(ch["dates"])
        when = tr(", ".join(_day(x) for x in ch["dates"]), "、".join(_day(x) for x in ch["dates"]))
        note = tr(f" We check it {every}, so changes between checks count once.", f"{every}確認しているため、確認の間の変更は1回と数えます。")
        out["changes"] = (_cell(tr("No changes", "変更なし"), tr(f"The published timetable didn't change this week.{note}",
                                                             f"今週、公表されている時刻表に変更はありませんでした。{note}"), status="none") if not n else
                          _cell(tr(f"{n} in 7 days", f"7日間で{n}回"), tr(f"The published timetable changed on {when}.{note}",
                                                                      f"公表されている時刻表が{when}に変更されました。{note}")))
    for key in ("rider_times", "opened", "shared", "signals", "slow_zones"):
        r = C.get(key)
        if not r:
            out[key] = _cell("–", tr("Not researched yet", "未調査"))
            continue
        as_of = _v(r, "as_of")
        detail = (tr(f"{as_of}. ", f"{as_of}時点。") if as_of else "") + (_v(r, "detail") or "")
        out[key] = _cell(_v(r, "value"), detail, r.get("sources", ()), r["status"])
    f = funding(cid)
    if f:
        F = f["F"]
        src = F["sources"]
        out["cover"] = _cell(_pct(f["cover"], 0), tr(f"of operating costs paid by fares · {F['scope']}, {F['period']}",
                                                     f"運営費のうち運賃でまかなう割合・{_v(F, 'scope')}、{_v(F, 'period')}"), src)
        out["cost"] = _cell(_usd(f["cost"]), tr("operating cost per ride", "乗車1回あたりの運営費"), src)
        out["subsidy"] = (_cell(_usd(f["subsidy"]), tr("paid by taxes and other sources, on top of the fare", "運賃のほかに、税金などでまかなう額"), src)
                          if f["subsidy"] > 0 else
                          _cell(tr("None", "なし"), tr(f"fares bring in ${-f['subsidy']:.2f} more than operating costs per ride",
                                                      f"乗車1回あたり、運賃収入が運営費を{_usd(-f['subsidy'])}上回っています"), src, "none"))
        if f["capital"] is None:
            out["capital"] = _cell("", _v(F, "capital_note") or "", src, "not_published")
        else:
            out["capital"] = _cell(tr(f"${f['capital_ride']:.2f} per ride", f"乗車1回あたり{_usd(f['capital_ride'])}"),
                                   tr(f"{_money(f['capital'])} a year on track, signals, stations and trains",
                                      f"線路、信号、駅、車両に年間{_money(f['capital'])}"), src)
            num["capital"] = f["capital_ride"]
        num.update(cover=f["cover"], cost=f["cost"], **({"subsidy": f["subsidy"]} if f["subsidy"] > 0 else {}))
    else:
        for k in ("cover", "cost", "subsidy", "capital"):
            out[k] = _cell("–", tr("Not researched yet", "未調査"))
    out["_num"] = num
    return out


# shares are drawn on a fixed 0-100% scale; dollar figures against the biggest one on the card
SHARE_BARS, MONEY_BARS = ("when", "where", "unexplained", "ontime", "cover"), ("cost", "subsidy", "capital")


def _bar(cell, frac):
    """A thin bar under a cell's figure, so a row can be compared at a glance."""
    if frac is None:
        return cell
    return cell.replace("</b>", f'</b><span class="rbar" aria-hidden="true"><i style="width:{100 * max(0.0, min(1.0, frac)):.1f}%"></i></span>', 1)


ROWS = [(("From our data this week", "今週のデータから"),
         [("when", ("Weakest time of day", "最も弱い時間帯")), ("where", ("Worst station", "最も弱い駅")),
          ("blamed", ("What the agency blamed", "事業者が挙げた原因")), ("unexplained", ("Unexplained misses", "説明のない欠便")),
          ("ontime", ("On time to the exact timetable", "時刻表どおりの運行")),
          ("hours", ("Hours", "運行時間")), ("changes", ("Timetable changes", "時刻表の変更"))]),
        (("Background", "背景"),
         [("rider_times", ("Times given to riders", "利用者に示す時刻")), ("opened", ("First line opened", "最初の路線の開業")), ("shared", ("Shares track with other railways", "他社線との直通")),
          ("signals", ("Signals", "信号")), ("slow_zones", ("Slow zones", "徐行区間"))]),
        (("Funding", "財源"),
         [("cover", ("Fares cover", "運賃でまかなう割合")), ("cost", ("Cost per ride", "乗車1回あたりの費用")),
          ("subsidy", ("Subsidy per ride", "乗車1回あたりの補助")), ("capital", ("Capital spending", "資本支出"))])]


def table(columns, me, rel):
    """columns: [(city module, rows dict)] in league order. me: the city whose page this is."""
    wait_tag = lambda r: f'<small class="rc-wait">{tr("not graded yet", "評価前")}</small>' if r.get("_waiting") else ""
    head = "".join(f'<th class="{"me" if c.CITY["id"] == me else ""}"><a href="{rel}{c.CITY["slug"]}/index.html">{esc(i18n.city_name(c.CITY))}</a>{wait_tag(r)}</th>'
                   for c, r in columns)
    body = []
    for group, rows in ROWS:
        body.append(f'<tr class="grp"><th colspan="{len(columns) + 1}">{esc(tr(*group))}</th></tr>')
        for key, label in rows:
            top = max((r["_num"].get(key, 0) for _, r in columns), default=0)
            frac = lambda r: (r["_num"].get(key) if key in SHARE_BARS else
                              (r["_num"][key] / top if key in MONEY_BARS and key in r["_num"] and top else None))
            cells = "".join(_bar(r[key], frac(r)).replace("<td class=\"", f"<td class=\"{'me ' if c.CITY['id'] == me else ''}", 1) for c, r in columns)
            body.append(f'<tr><th scope="row">{esc(tr(*label))}</th>{cells}</tr>')
    notes = "".join(f"<li><b>{esc(i18n.city_name(c.CITY))}{tr(':', '：')}</b> {esc(_v(CONTEXT['cities'][c.CITY['id']]['funding'], 'note'))}</li>"
                    for c, _ in columns if CONTEXT["cities"].get(c.CITY["id"], {}).get("funding"))
    yen = any(CONTEXT["cities"].get(c.CITY["id"], {}).get("funding", {}).get("currency") == "JPY" for c, _ in columns)
    cols = '<colgroup><col class="lab">' + "<col>" * len(columns) + '</colgroup>'
    fx = (tr(f'<li>Yen are converted at {esc(CONTEXT["fx"]["note"])}.</li>',
             f'<li>円は{esc(_v(CONTEXT["fx"], "note"))}でドルに換算しています。</li>') if yen else "")
    if any(CONTEXT["cities"].get(c.CITY["id"], {}).get("funding", {}).get("currency") == "AUD" for c, _ in columns):
        fx += tr(f'<li>Australian dollars are converted at {esc(CONTEXT["fx"]["note_AUD"])}.</li>',
                 f'<li>豪ドルは{esc(CONTEXT["fx"]["note_AUD_ja"])}で米ドルに換算しています。</li>')
    if any(CONTEXT["cities"].get(c.CITY["id"], {}).get("funding", {}).get("currency") == "GBP" for c, _ in columns):
        fx += tr(f'<li>Pounds are converted at {esc(CONTEXT["fx"]["note_GBP"])}.</li>',
                 f'<li>ポンドは{esc(CONTEXT["fx"]["note_GBP_ja"])}で米ドルに換算しています。</li>')
    if i18n.ja():
        fx += f'<li>円の表示は、ドルの金額を同じ1ドル＝約{i18n.YEN_PER_USD}円で換算した目安です。</li>'
    return (f'<div class="tbl rc"><table style="min-width:{108 + 180 * len(columns)}px">{cols}<thead><tr><th></th>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'
            f'<details class="rc-notes"><summary>{tr("How the funding figures compare", "財源の数字の比べ方")}</summary><ul>{notes}{fx}</ul></details>')


def line_card(city, comp):
    """The rows from our data for one line, plus the time-of-day breakdown."""
    r = rows_for(city, comp)
    strip = lambda cell: cell.replace("<td", "<dd").replace("</td>", "</dd>")
    dl = "".join(f"<dt>{esc(tr(*label))}</dt>{strip(r[key])}" for key, label in ROWS[0][1] if key not in ("hours", "changes"))
    bands = "".join(f"<tr><td>{esc(band(n))}</td><td>{s:,}</td><td>{r_:,}</td><td>{_pct(r_ / s) if s else '–'}</td></tr>" for n, s, r_ in comp["bands"] if s)
    ths = "".join(f"<th>{tr(*h)}</th>" for h in (("Time of day", "時間帯"), ("Scheduled stops", "予定の停車"), ("Ran", "運行"), ("Share", "割合")))
    return (f'<div class="receipt rc-line"><dl>{dl}</dl></div>'
            f'<div class="tbl"><table><thead><tr>{ths}</tr></thead><tbody>{bands}</tbody></table></div>')
