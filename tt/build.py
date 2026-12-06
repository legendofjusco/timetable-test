"""Build the Timetable Test site (static HTML) from the scored days.

Every number on a page comes from the day files in data/days/, and every day file can be rebuilt
from the raw live-feed snapshots, so the chain from page to source stays unbroken.
Each city gets its own folder (chicago/, new-york/, ...); the home page ranks every city with a full week.
"""
import copy
import csv
import datetime
import glob
import html
import io
import json
import os
import re
import shutil
import statistics
from zoneinfo import ZoneInfo

from . import i18n, og, report, speakup
from .i18n import city_name, field, place, tr
from .cities import CITIES, ORDER
WINDOW = 7                 # days in a ranking
MIN_TRIPS = 200            # scheduled trips in the window to be eligible for a superlative
FULL_DAY = .9              # a day counts as full when we were recording at least 90% of it
FIRST_GRADE_DAYS = 7       # full days of data before a system shows any grade

# ---------- grading (fixed scale, the same for every city) ----------
GRADE_CUTS = [(90, "A"), (80, "B"), (70, "C"), (60, "D"), (0, "F")]
WEIGHTS = {"delivered": .4, "wait": .3, "bunching": .2, "longwait": .1}
LW_ZERO = 10               # unpromised long waits a day in each direction that earn 0 points (0 earns 100)


def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def points(m):
    """0-100 points per measure. Delivered: 80% = 0, 99% = 100. Excess wait: 5 min = 0, 0.5 min = 100.
    Bunching: 25% of gaps = 0, 2% = 100. Long waits the timetable didn't promise: 10 a day each way = 0, none = 100."""
    p = {"delivered": 100 * clamp((m["delivered"] - .80) / .19) if m["delivered"] is not None else None,
         "wait": 100 * clamp((5 - m["excess_wait"]) / 4.5) if m["excess_wait"] is not None else None,
         "bunching": 100 * clamp((.25 - m["bunching"]) / .23) if m["bunching"] is not None else None,
         "longwait": 100 * clamp((LW_ZERO - m["longwait"]) / LW_ZERO) if m.get("longwait") is not None else None}
    use = {k: v for k, v in p.items() if v is not None and k in WEIGHTS}
    if not use:
        return p, None
    wsum = sum(WEIGHTS[k] for k in use)
    return p, sum(WEIGHTS[k] * v for k, v in use.items()) / wsum


def coverage_note(comp):
    if comp is None or comp >= .995:
        return ""
    return tr(f"We were recording {pct(comp)} of that time. The rest is left out, not counted as missing trains.",
              f"この期間の{pct(comp)}を記録できました。記録できなかった時間は運休として数えず、除外しています。")


def pts_tag(part, none="–"):
    """What a measure adds to the score, out of what it could add: (added, could add) from breakdown(). The three
    always sum to the score."""
    if part is None or part[0] < .05:
        return f'<small>{none}</small>'
    got, cap = part[1], part[0]
    return f'<small>{tr(f"{got:.1f}/{cap:.0f}", f"{got:.1f}／{cap:.0f}点")}</small>'


def measure_name(k):
    return {"delivered": tr("Trains that ran", "運行した電車"), "wait": tr("Extra wait", "余分な待ち時間"),
            "bunching": tr("Bunching", "間隔の詰まり"), "longwait": tr("Long waits", "長い待ち")}[k]


def promise_html(gap, scope):
    """The timetable's promise, next to the grade: how often trains are scheduled."""
    if not gap:
        return ""
    if i18n.ja():
        note = "・".join(x for x in ({"typical line": "標準的な路線"}.get(scope, scope), "片方向", "7時〜19時") if x)
        return f'<span class="promise">ダイヤ上の間隔：<b>{every(gap)}</b> <small>（{esc(note)}）</small></span>'
    note = ", ".join(x for x in (scope, "each way", "7:00 to 19:00") if x)
    return f'<span class="promise">Scheduled: a train <b>{every(gap)}</b> <small>{esc(note)}</small></span>'


def pts_of(got, cap):
    """'19.9/20 pts', with 'pts' dropped on narrow screens so it stays on one line."""
    return tr(f'{got:.1f}/{cap:.0f}<span class="u"> pts</span>', f"{got:.1f}／{cap:.0f}点")


def split_html(values, bd):
    """The score taken apart: one tube per measure, as long as the share of 100 it can add, lit as far as it scored."""
    cols = []
    for k, (cap, got) in bd.items():
        if cap < .05:
            continue
        cols.append(f'<span class="col" style="flex:{cap:.2f}"><span class="bar"><i style="width:{100 * got / cap:.1f}%"></i></span>'
                    f'<span class="k">{measure_name(k)}</span><span class="v">{values.get(k, "–")}</span><span class="p">{pts_of(got, cap)}</span></span>')
    return f'<span class="split">{"".join(cols)}</span>'


def lw_rate(v):
    """Long waits the timetable didn't promise, per day in each direction."""
    return "–" if v is None else tr(f"{v:.1f} a day", f"1日{v:.1f}回")


def hero_facts(score, delivered, wait, bunching, rel, bd=None, gap=None, scope="typical line", explain=True, longwait=None):
    """The headline: the score, taken apart into the three measures it's made of, then the timetable's promise.
    explain: the paragraph on how the score works (city pages); line pages just link to it."""
    values = {"delivered": pct(delivered), "wait": mins(wait), "bunching": pct(bunching) if bunching is not None else tr("n/a", "―"),
              "longwait": lw_rate(longwait)}
    if bd:
        body = split_html(values, bd)
    else:
        body = f'<span class="parts">{fact_parts(delivered, wait, bunching)}</span>'
    w = {k: int(v * 100) for k, v in WEIGHTS.items()}
    note = tr(f'A score out of 100 on a fixed scale, the same for every city. Trains that ran can add up to {w["delivered"]} points, '
              f'extra wait {w["wait"]}, bunching {w["bunching"]}, and long waits {w["longwait"]}. How often trains are scheduled isn\u2019t graded. '
              f'It\u2019s shown so a sparse timetable can\u2019t hide behind a good grade. ',
              f'100点満点、全都市共通の基準です。運行した電車で最大{w["delivered"]}点、余分な待ち時間で{w["wait"]}点、間隔の詰まりで{w["bunching"]}点、長い待ちで{w["longwait"]}点。'
              f'運転本数そのものは採点しませんが、本数の少ないダイヤが良い成績の陰に隠れないよう、あわせて表示しています。') if explain else ""
    return (f'<span class="big num">{"–" if score is None else f"{score:.1f}"}<span class="of"> / 100</span></span>'
            f'{body}{promise_html(gap, scope)}'
            f'<span class="scale-note">{note}<a href="{rel}how.html#the-grade">{tr("How the grade works", "評価の仕組み")}</a></span>')


def fact_parts(delivered, wait, bunching):
    """'95.7% of trains ran · 0.7 min extra wait · 0.7% bunched', for a headline without a score."""
    if i18n.ja():
        parts = [f"運行率 <b>{pct(delivered)}</b>", f"余分な待ち時間 <b>{mins(wait)}</b>",
                 f"間隔の詰まり <b>{pct(bunching)}</b>" if bunching is not None else "間隔の詰まりは対象外"]
    else:
        parts = [f"<b>{pct(delivered)}</b> of trains ran", f"<b>{mins(wait)}</b> extra wait",
                 f"<b>{pct(bunching)}</b> bunched" if bunching is not None else "bunching not graded"]
    return " · ".join(f"<span>{x}</span>" for x in parts) if not i18n.ja() else "・".join(f"<span>{x}</span>" for x in parts)


def in_days(d):
    """' (in 6 days)' from today, for a first-grade date."""
    if d is None:
        return ""
    n = (d - datetime.date.today()).days
    if i18n.ja():
        return "" if n < 0 else "（今日）" if n == 0 else "（明日）" if n == 1 else f"（あと{n}日）"
    return "" if n < 0 else " (today)" if n == 0 else " (tomorrow)" if n == 1 else f" (in {n} days)"


def pending_facts(delivered, wait, bunching, n_full, due, rel, gap=None, scope="typical line", due_date=None):
    """The headline while a system is still collecting its first week: the measures, no score."""
    note = tr(f'A system gets its first grade after {FIRST_GRADE_DAYS} full days of data. '
              f'{n_full} of {FIRST_GRADE_DAYS} so far, so the first grade is expected {esc(due)}{in_days(due_date)}. ',
              f'データが丸{FIRST_GRADE_DAYS}日分そろうと、最初の評価が出ます。現在{FIRST_GRADE_DAYS}日中{n_full}日。'
              f'初回評価は{esc(due)}の予定です{in_days(due_date)}。')
    return (f'<span class="big">{tr("Not graded yet", "評価前")}</span>'
            f'<span class="parts">{fact_parts(delivered, wait, bunching)}</span>{promise_html(gap, scope)}'
            f'<span class="scale-note">{note}<a href="{rel}how.html#the-grade">{tr("How the grade works", "評価の仕組み")}</a></span>')


def city_longwait(per):
    """City-wide unpromised long waits a day in each direction, weighted like the grade (by scheduled stops)."""
    g = [m for m in per.values() if m["score"] is not None and m.get("longwait") is not None]
    s = sum(m["sched_events"] for m in g)
    return sum(m["longwait"] * m["sched_events"] for m in g) / s if s else None


def city_parts(per):
    """City-wide trains ran, extra wait and bunching, for the headline (the grade itself averages the lines' scores)."""
    g = [m for m in per.values() if m["score"] is not None]
    s = sum(m["sched_events"] for m in g)
    seen = sum(m["seen_events"] for m in g)
    w = [m for m in g if m["excess_wait"] is not None]
    ww = sum(m["sched_events"] for m in w)
    bden = sum(m["bunch_den"] for m in g if m["bunching"] is not None)
    return (seen / s if s else None,
            sum(m["excess_wait"] * m["sched_events"] for m in w) / ww if ww else None,
            sum(m["bunch_n"] for m in g if m["bunching"] is not None) / bden if bden else None)


def grade(score):
    if score is None:
        return "–"
    return next(g for cut, g in GRADE_CUTS if score >= cut)


GRADE_COLOR = {"A": "#3dffa0", "B": "#b8f84a", "C": "#ffd23a", "D": "#ff9a3a", "F": "#ff4a6a", "–": "#5a6274"}


# ---------- aggregation ----------
def load_days(root, cid):
    days = []
    for p in sorted(glob.glob(os.path.join(root, "days", cid, "*.json"))):
        days.append(json.load(open(p, encoding="utf-8")))
    return days


def measures(day_list, lid):
    s = dict(del_num=0, del_den=0, ew_obs=0.0, ew_sched=0.0, ew_w=0, bunch_n=0, bunch_den=0, runs=0, delayed=0, trips=0, alerts=0,
             d_runs=0)
    elig = False
    lw, lw_days, worst, unp, unp_dirs = [0, 0], 0, None, 0, 0
    for d in day_list:
        L = d["lines"].get(lid)
        if not L:
            continue
        if L.get("long_waits") is not None:
            lw[0] += L["long_waits"][0]; lw[1] += L["long_waits"][1]; lw_days += 1
            if len(L["long_waits"]) > 2 and L.get("lw_dirs"):    # graded from the November 2026 method on
                unp += L["long_waits"][2]; unp_dirs += L["lw_dirs"]
        w_ = L.get("worst_wait")
        if w_ and (worst is None or w_["g"] > worst["g"]):
            worst = dict(w_, date=d["date"], line=lid)
        for k in ("del_num", "del_den", "ew_obs", "ew_sched", "ew_w", "bunch_n", "bunch_den"):
            s[k] += L[k]
        s["runs"] += L["runs_seen"]; s["trips"] += L["sched_trips"]
        s["alerts"] += len(L.get("alerts", []))
        # lateness counts only from the day a city's lateness was first measured (Atlanta: December 1, 2026)
        since = CITIES[d["city"]].CITY.get("delays_from", "") if d.get("city") in CITIES else ""
        if d["date"] >= since:
            s["d_runs"] += L["runs_seen"]; s["delayed"] += L["runs_delayed"]
            if L.get("no_delays"):
                s["no_delays"] = True
        elig = elig or L.get("bunch_eligible")
    m = {
        "delivered": s["del_num"] / s["del_den"] if s["del_den"] else None,
        "excess_wait": max(0.0, (s["ew_obs"] - s["ew_sched"]) / s["ew_w"] / 60) if s["ew_w"] else None,
        "bunching": (s["bunch_n"] / s["bunch_den"] if s["bunch_den"] else 0.0) if elig else None,
        "delays": s["delayed"] / s["d_runs"] if s["d_runs"] and not s.get("no_delays") else None,
        "alerts": s["alerts"], "trips": s["trips"], "sched_events": s["del_den"], "seen_events": s["del_num"],
        "runs": s["runs"], "runs_delayed": s["delayed"], "delay_runs": s["d_runs"], "bunch_n": s["bunch_n"], "bunch_den": s["bunch_den"],
        "gap": sched_gap(day_list, lid),
        "long_waits": lw if lw_days else None, "worst_wait": worst,
        "longwait": unp / unp_dirs if unp_dirs else None, "unpromised": unp,
    }
    m["points"], m["score"] = points(m)
    m["grade"] = grade(m["score"])
    return m


def sched_gap(day_list, lid):
    """The timetable's promise for a line: its typical scheduled gap between trains each way, 7am to 7pm (the middle
    of the days in the window, so a weekend doesn't set it). Shown next to the grade; never part of it."""
    v = [d["lines"][lid]["sched_gap"] for d in day_list if d["lines"].get(lid, {}).get("sched_gap")]
    return statistics.median(v) if v else None


def city_gap(per_line):
    """The typical line's scheduled gap: the middle of the lines' gaps."""
    v = [m["gap"] for m in per_line.values() if m.get("gap") and m["trips"]]
    return statistics.median(v) if v else None


def history_points(days, lids):
    """One point per day from the first full week: (date, score of the 7 days ending that day)."""
    pts = []
    for i in range(WINDOW - 1, len(days)):
        win = days[i - WINDOW + 1:i + 1]
        per = {lid: measures(win, lid) for lid in lids}
        sc = per[lids[0]]["score"] if len(lids) == 1 else city_grade(per)
        if sc is not None:
            pts.append((days[i]["date"], sc))
    return pts


ALL_COLORS = ["#ff4fd8", "#3dd8ff", "#ffd23a", "#3dffa0", "#ff8a3a", "#a98bff", "#ff4a6a", "#b8f84a", "#2f8bff", "#e9ecf3",
              "#ffa8e8", "#7af0d0"]


def history_all_html(graded, found):
    """Every graded system's score over time on one chart, for the home page. Same points as each city page's chart."""
    series = []
    for r in graded:
        C = r["city"].CITY
        pts = history_points(found.get(C["id"], []), [L["id"] for L in r["city"].LINES])
        if len(pts) >= 2:
            series.append((C, pts))
    if len(series) < 2:
        return ""
    W, H, L_, R_, T_, B_ = 760, 320, 34, 128, 12, 26
    allp = [p for _, pts in series for p in pts]
    d0 = min(datetime.date.fromisoformat(d) for d, _ in allp)
    d1 = max(datetime.date.fromisoformat(d) for d, _ in allp)
    span = max(1, (d1 - d0).days)
    floor = max(0, min(50, int(min(v for _, v in allp) // 10) * 10 - 10))
    X = lambda iso: L_ + (W - L_ - R_) * (datetime.date.fromisoformat(iso) - d0).days / span
    Y = lambda v: T_ + (H - T_ - B_) * (1 - (v - floor) / (100 - floor))
    grid = ""
    for cut, g in GRADE_CUTS:
        if cut > floor:
            grid += f'<line x1="{L_}" x2="{W - R_}" y1="{Y(cut):.1f}" y2="{Y(cut):.1f}" stroke="#2b3142" stroke-dasharray="3 4"/>'
            grid += f'<text x="{L_ - 8}" y="{Y(cut) + 4:.1f}" text-anchor="end">{cut}</text>'
    grid += f'<line x1="{L_}" x2="{W - R_}" y1="{Y(floor):.1f}" y2="{Y(floor):.1f}" stroke="#2b3142"/>'
    grid += f'<text x="{L_ - 8}" y="{Y(floor) + 4:.1f}" text-anchor="end">{floor}</text>'
    lines, labels = "", []
    for k, (C, pts) in enumerate(series):
        col = ALL_COLORS[k % len(ALL_COLORS)]
        path = " ".join(f'{"M" if j == 0 else "L"}{X(d):.1f} {Y(v):.1f}' for j, (d, v) in enumerate(pts))
        name = esc(city_name(C))
        lines += (f'<g><title>{name}{tr(": ", "：")}{pts[-1][1]:.1f} ({grade(pts[-1][1])})</title>'
                  f'<path d="{path}" fill="none" stroke="{col}" stroke-width="2" stroke-linejoin="round" opacity=".9"/>'
                  f'<circle cx="{X(pts[-1][0]):.1f}" cy="{Y(pts[-1][1]):.1f}" r="3" fill="{col}"/></g>')
        labels.append([Y(pts[-1][1]), name, col, pts[-1][1]])
    # end labels, nudged apart so they don't overlap
    labels.sort()
    for j in range(1, len(labels)):
        labels[j][0] = max(labels[j][0], labels[j - 1][0] + 13)
    over = labels[-1][0] - (H - B_)
    if over > 0:
        for lb in labels:
            lb[0] -= over
    lab = "".join(f'<text x="{W - R_ + 8}" y="{y + 4:.1f}" fill="{col}">{name} {v:.0f}</text>' for y, name, col, v in labels)
    xl = "".join(f'<text x="{X(d.isoformat()):.1f}" y="{H - 6}" text-anchor="{a}">{esc(day_label(d.isoformat()))}</text>'
                 for d, a in ((d0, "start"), (d1, "end")))
    aria = tr("Every system's score over time", "全都市の得点の推移")
    svg = (f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{esc(aria)}" '
           f'style="width:100%;height:auto;font:500 11px var(--mono);fill:var(--muted)">{grid}{lines}{lab}{xl}</svg>')
    lede = tr("Each line is one system. Each dot is its score for the 7 days before that day, starting after its first full week. "
              "Starting November 22, 2026, scores also count long waits. So a line can jump on that day even if service didn't change.",
              "線は1つの都市を表します。各点は、その日までの7日間の得点です。最初の1週間がそろった日から始まります。"
              "2026年11月22日からは、長い待ちも得点に入れています。そのため、運行が変わっていなくても、その日に線が上下することがあります。")
    return f'<section><h2>{tr("Over time", "これまでの推移")}</h2><p class="lede">{lede}</p><div class="chart">{svg}</div></section>'


def history_html(days, lids, color, pending=False):
    """The score over time: one point per day, each the score of the 7 days ending that day, worked out the same way
    as the current grade. lids: one line id for a line page, every line id for a city page."""
    if pending or len(days) < WINDOW + 1:
        return ""
    pts = history_points(days, lids)
    if len(pts) < 2:
        return ""
    W, H, L_, R_, T_, B_ = 720, 230, 34, 30, 12, 26
    d0 = datetime.date.fromisoformat(pts[0][0])
    span = max(1, (datetime.date.fromisoformat(pts[-1][0]) - d0).days)
    X = lambda iso: L_ + (W - L_ - R_) * (datetime.date.fromisoformat(iso) - d0).days / span
    # the scale runs from 100 down to at least 50, and lower when a score is lower, so the chart isn't mostly empty
    floor = max(0, min(50, int(min(v for _, v in pts) // 10) * 10 - 10))
    Y = lambda v: T_ + (H - T_ - B_) * (1 - (v - floor) / (100 - floor))
    grid = ""
    for cut, g in GRADE_CUTS:
        top = {"A": 100, "B": 90, "C": 80, "D": 70, "F": 60}[g]
        if cut:
            grid += f'<line x1="{L_}" x2="{W - R_}" y1="{Y(cut):.1f}" y2="{Y(cut):.1f}" stroke="#2b3142" stroke-dasharray="3 4"/>'
            grid += f'<text x="{L_ - 8}" y="{Y(cut) + 4:.1f}" text-anchor="end">{cut}</text>'
        grid += f'<text x="{W - R_ + 10}" y="{Y((max(cut, floor) + top) / 2) + 4:.1f}" fill="{GRADE_COLOR[g]}">{g}</text>'
    grid += f'<line x1="{L_}" x2="{W - R_}" y1="{Y(floor):.1f}" y2="{Y(floor):.1f}" stroke="#2b3142"/>'
    grid += f'<text x="{L_ - 8}" y="{Y(floor) + 4:.1f}" text-anchor="end">{floor}</text>'
    path = " ".join(f'{"M" if k == 0 else "L"}{X(d):.1f} {Y(v):.1f}' for k, (d, v) in enumerate(pts))
    dots = "".join(f'<circle cx="{X(d):.1f}" cy="{Y(v):.1f}" r="3.2" fill="{GRADE_COLOR[grade(v)]}"><title>{esc(day_label(d))}{tr(": ", "：")}{v:.1f} ({grade(v)})</title></circle>'
                   for d, v in pts)
    marks = [pts[0][0], pts[-1][0]] + ([pts[len(pts) // 2][0]] if len(pts) >= 15 else [])
    xl = "".join(f'<text x="{X(d):.1f}" y="{H - 6}" text-anchor="{"start" if d == pts[0][0] else "end" if d == pts[-1][0] else "middle"}">{esc(day_label(d))}</text>' for d in marks)
    first, last = pts[0][1], pts[-1][1]
    lo, hi = min(pts, key=lambda x: x[1]), max(pts, key=lambda x: x[1])
    lede = tr(f"Each dot is the score for the 7 days before that day. "
              f"It was {first:.1f} on {day_label(pts[0][0])} and is {last:.1f} now. "
              f"The best week ended {day_label(hi[0])} ({hi[1]:.1f}). The worst week ended {day_label(lo[0])} ({lo[1]:.1f}). "
              f"Starting November 22, 2026, scores also count long waits. So the line can jump on that day even if service didn't change.",
              f"各点は、その日までの7日間の得点です。"
              f"{day_label(pts[0][0])}は{first:.1f}点で、今は{last:.1f}点です。"
              f"いちばん良かった週は{day_label(hi[0])}まで（{hi[1]:.1f}点）、いちばん悪かった週は{day_label(lo[0])}まで（{lo[1]:.1f}点）です。"
              f"2026年11月22日からは、長い待ちも得点に入れています。そのため、運行が変わっていなくても、その日に線が上下することがあります。")
    svg = (f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{tr("Score over time", "得点の推移")}" style="width:100%;height:auto;font:500 11px var(--mono);fill:var(--muted)">'
           f'{grid}<path d="{path}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round"/>{dots}{xl}</svg>')
    return f'<section><h2>{tr("Over time", "これまでの推移")}</h2><p class="lede">{lede}</p><div class="chart">{svg}</div></section>'


def city_waits(per):
    """A city's long waits (every line's added up) and its single worst wait, from the lines' measures."""
    have = [m for m in per.values() if m.get("long_waits")]
    worst = max((m["worst_wait"] for m in per.values() if m.get("worst_wait")), key=lambda w: w["g"], default=None)
    return {"long_waits": [sum(m["long_waits"][0] for m in have), sum(m["long_waits"][1] for m in have)] if have else None,
            "worst_wait": worst}


def waits_html(m, tz, lines=None):
    """Shown, never graded: waits of more than 15 minutes between trains at the busiest station, and the worst wait.
    lines: {line id: line} on a city page, to say which line the worst wait was on."""
    lw, w = m.get("long_waits"), m.get("worst_wait")
    if not lw and not w:
        return ""
    parts = []
    if lw:
        parts.append(tr(f'Long waits (over 15 min): <b>{lw[0]}</b> <small>the timetable had {lw[1]}</small>',
                        f'15分を超える待ち：<b>{lw[0]}回</b> <small>（ダイヤ上は{lw[1]}回）</small>'))
    if w:
        mins_ = round(w["g"] / 60)
        when = f'{day_label(w["date"])} {clock(w["date"], w["t1"], tz)}'
        on = esc(line_title(lines[w["line"]])) if lines and w.get("line") in lines else ""
        sg = f'{round(w["sg"] / 60)}' if w.get("sg") else None
        parts.append(tr(f'Worst wait: <b>{mins_} min</b> <small>{on + ", " if on else ""}toward {esc(w["toward"])}, {when}'
                        f'{f", scheduled every {sg} min" if sg else ""}</small>',
                        f'最長の待ち：<b>{mins_}分</b> <small>（{on + "・" if on else ""}{esc(w["toward"])}方面・{when}'
                        f'{f"・予定は{sg}分ごと" if sg else ""}）</small>'))
    note = tr("At the busiest station, while trains are scheduled. Long waits the timetable didn't promise count for 10 points of the grade. The worst wait is shown, not graded.",
              "最も列車の多い駅、運行時間内。ダイヤにない長い待ちは評価の10点分に含みます。最長の待ちは表示のみで、評価には含みません。")
    return f'<span class="promise waits">{"<br>".join(parts)}<small>{note}</small></span>'


def every(sec):
    n = max(1, round(sec / 60))
    return tr(f"every {n} min", f"約{n}分ごと")


def breakdown(per_line):
    """How much each measure adds to the score: {measure: [points it could add, points it added]}. Weighted the
    same way as the grade, so the three 'added' numbers sum to the score exactly. A line without bunching
    hands that share to its other two measures, as its own score does."""
    g = [m for m in per_line.values() if m["score"] is not None]
    w = sum(m["sched_events"] for m in g)
    if not w:
        return None
    out = {k: [0.0, 0.0] for k in WEIGHTS}
    for m in g:
        use = {k: v for k, v in m["points"].items() if v is not None and k in WEIGHTS}
        ws = sum(WEIGHTS[k] for k in use)
        for k, v in use.items():
            share = m["sched_events"] / w * WEIGHTS[k] / ws
            out[k][0] += 100 * share
            out[k][1] += share * v
    return out


def city_grade(per_line):
    w = sum(m["sched_events"] for m in per_line.values() if m["score"] is not None)
    if not w:
        return None
    return sum(m["score"] * m["sched_events"] for m in per_line.values() if m["score"] is not None) / w


# ---------- formatting ----------
def esc(x):
    return html.escape(str(x), quote=True)


def pct(x, nd=1):
    return "–" if x is None else f"{x * 100:.{nd}f}%"


def mins(x):
    return "–" if x is None else tr(f"{x:.1f} min", f"{x:.1f}分")


def fmt_n(n):
    return f"{n:,}"


def day_label(iso, short=False):
    d = datetime.date.fromisoformat(iso)
    if i18n.ja():
        w = i18n.WEEKDAY_JA[d.weekday()]
        return w if short else f"{d.month}月{d.day}日（{w}）"
    return f"{d:%a %b} {d.day}" if not short else d.strftime("%a")


def clock(date_iso, secs, tz):
    d = datetime.date.fromisoformat(date_iso)
    t = datetime.datetime(d.year, d.month, d.day, tzinfo=tz) + datetime.timedelta(seconds=secs)
    return f"{t:%H:%M}"


def clock_s(date_iso, secs, tz):
    d = datetime.date.fromisoformat(date_iso)
    t = datetime.datetime(d.year, d.month, d.day, tzinfo=tz) + datetime.timedelta(seconds=secs)
    return f"{t:%H:%M:%S}"


def over_tag(i):
    """Under a long wait: how much longer it was than the timetable's gap, which is what the list is ranked by."""
    if i["kind"] != "gap":
        return ""
    over = round((i["gap_s"] - i["sched_gap_s"]) / 60)
    return "<small>" + tr(f"+{over} min over", f"予定より+{over}分") + "</small>"


def gap_min(s):
    return tr(f"{round(s / 60)} min", f"{round(s / 60)}分")


# ---------- page shell ----------
CSS = r"""
:root {
  color-scheme: dark;
  /* Layout: one narrow reading column on phones, a wide scoreboard grid on desktop. */
  --bg: #05060a; --surface: #0b0d14; --surface-2: #11141d; --rule: #1b1f2b;
  --ink: #e9ecf3; --ink-2: #aab2c3; --muted: #6e7789; --accent: #ff4fd8;
  --display: "Big Shoulders Display", "Arial Narrow", "Helvetica Neue", Arial, sans-serif;
  --body: "IBM Plex Sans", "Helvetica Neue", Arial, sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, "SFMono-Regular", Menlo, monospace;
  --s1: 4px; --s2: 8px; --s3: 12px; --s4: 16px; --s5: 24px; --s6: 32px; --s7: 48px; --s8: 72px;
}
* { box-sizing: border-box; }
html, body { margin: 0; }
body { background: var(--bg); color: var(--ink); font: 400 16px/1.55 var(--body); padding-inline: 16px; }
a { color: inherit; text-decoration-color: rgba(255,255,255,.28); text-underline-offset: 3px; }
a:hover { text-decoration-color: currentColor; }
a:focus-visible, button:focus-visible { outline: 2px solid #fff; outline-offset: 3px; border-radius: 4px; }
.wrap { max-width: 1120px; margin: 0 auto; padding-block: var(--s5) var(--s8); }
.sample { position: sticky; top: env(safe-area-inset-top, 0px); z-index: 5; margin-inline: -16px; padding: 7px 16px; text-align: center;
  background: repeating-linear-gradient(-45deg, #2a2208 0 12px, #1d1806 12px 24px); color: #ffd23a;
  font: 600 12px/1.3 var(--mono); letter-spacing: .12em; text-transform: uppercase; border-bottom: 1px solid #4a3c0c; }
header.top { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: var(--s3) var(--s5); padding-block: var(--s3) var(--s6); }
.mark { font: 800 26px/1 var(--display); letter-spacing: .14em; text-transform: uppercase; text-decoration: none; color: #fff;
  text-shadow: 0 0 6px var(--accent), 0 0 22px rgba(255,79,216,.6); }
.mark span { color: var(--accent); }
.status { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 0; margin: calc(-1 * var(--s4)) 0 var(--s5); font: 500 12px/1.5 var(--mono); color: var(--muted); }
.status > span:not(:empty) + span:not(:empty)::before { content: "·"; margin: 0 8px; color: #3a4152; }
.status b { color: var(--ink-2); font-weight: 600; }
.status .st-next b { color: var(--accent); text-shadow: 0 0 8px rgba(255,79,216,.45); }
.toast { position: fixed; left: 50%; bottom: 24px; z-index: 20; transform: translate(-50%, 12px); opacity: 0; transition: opacity .4s, transform .4s;
  width: max-content; max-width: min(420px, calc(100% - 32px)); padding: 12px 18px; border-radius: 14px; background: #0b0d14; border: 1px solid var(--accent); color: #fff;
  font: 600 14px/1.3 var(--mono); text-align: center; box-shadow: 0 0 18px rgba(255,79,216,.35); pointer-events: none; }
.toast.on { opacity: 1; transform: translate(-50%, 0); }
@media (prefers-reduced-motion: reduce) { .toast { transition: none; } }
.status .units { margin-left: auto; font: 600 11px/1 var(--mono); letter-spacing: .06em; color: var(--ink-2); background: none; border: 1px solid #2b3142; border-radius: 999px; padding: 5px 10px; cursor: pointer; }
.status .units[aria-pressed="true"] { color: #fff; border-color: var(--accent); box-shadow: 0 0 8px rgba(255,79,216,.35); }
.status abbr.q { margin-left: 8px; display: inline-grid; place-items: center; width: 16px; height: 16px; border-radius: 50%; border: 1px solid #3a4152; font-size: 10px; text-decoration: none; cursor: help; }
nav.crumbs { display: flex; flex-wrap: wrap; gap: var(--s2) var(--s4); font: 500 13px/1.4 var(--mono); color: var(--muted); }
nav.crumbs a { color: var(--ink-2); }
nav.crumbs a.lang { color: var(--ink); border: 1px solid #2b3142; border-radius: 999px; padding: 2px 10px; text-decoration: none; }
nav.crumbs a.lang:hover { border-color: var(--accent); }
html[lang="ja"] body { font-family: "IBM Plex Sans JP", "Hiragino Sans", "Hiragino Kaku Gothic ProN", "Noto Sans JP", "Yu Gothic", Meiryo, sans-serif; line-break: strict; }
h1, h2, h3 { font-family: var(--display); font-weight: 800; letter-spacing: .02em; line-height: 1; margin: 0; text-wrap: balance; }
h1 { font-size: clamp(44px, 9vw, 92px); text-transform: uppercase; }
h2 { font-size: clamp(26px, 4vw, 34px); text-transform: uppercase; letter-spacing: .05em; }
h3 { font-size: 22px; text-transform: uppercase; letter-spacing: .05em; }
.eyebrow { font: 500 12px/1.3 var(--mono); letter-spacing: .16em; text-transform: uppercase; color: var(--muted); }
.lede { color: var(--ink-2); max-width: 62ch; margin: var(--s3) 0 0; }
section { margin-top: var(--s7); }
section > h2 + p, section > h2 + .eyebrow { margin-top: var(--s2); }
.num { font-variant-numeric: tabular-nums; }
.mono { font-family: var(--mono); }
.muted { color: var(--muted); }

/* grades: the one loud thing */
.grade { font: 900 1em/1 var(--display); color: var(--g); text-shadow: 0 0 .06em var(--g), 0 0 .3em var(--g); }
.hero { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: var(--s5) var(--s6); align-items: center; margin-top: var(--s5); }
.hero .grade { font-size: clamp(120px, 26vw, 220px); }
.hero .facts { display: grid; gap: var(--s3); min-width: 0; }
h1.balance { text-wrap: balance; }
/* the home headline: three neon tubes, one color per line (the same as the link preview) */
h1.neon3 span { display: block; color: var(--t); text-shadow: 0 0 .03em var(--n), 0 0 .14em var(--n), 0 0 .4em var(--n); }
h1.neon3 span:nth-child(1) { --n: #2fd6ff; --t: #b4f0ff; }
h1.neon3 span:nth-child(2) { --n: #ff4fd8; --t: #ffbcef; }
h1.neon3 span:nth-child(3) { --n: #3dffa0; --t: #b2ffd9; }
.hero .scale-note { color: var(--ink-2, #c9cfdb); font-size: .95rem; line-height: 1.5; max-width: 62ch; }
.source { margin: var(--s3) 0 0; max-width: 72ch; font: 500 12.5px/1.5 var(--mono); color: var(--muted); }
.work-tag { display: inline-block; margin-left: 6px; padding: 0 5px; border-radius: 3px; font: 600 11px/1.5 var(--mono); color: #ffd23a;
  background: repeating-linear-gradient(45deg, rgba(255,210,58,.22) 0 3px, transparent 3px 6px); border: 1px solid rgba(255,210,58,.45); }
.work-alt { margin-top: var(--s3); }
.ja-notice { display: block; margin-top: 4px; }
.verdict { display: inline-block; margin-right: 6px; padding: 1px 7px; border-radius: 4px; font: 700 11.5px/1.6 var(--mono); text-transform: uppercase; letter-spacing: .04em; }
.verdict.ok, .verdict.no { color: #cfd5e1; border: 1px solid #3a4152; background: rgba(255,255,255,.03); }
.split .p { white-space: nowrap; }
@media (max-width: 560px) { .split .p .u { display: none; } }
.rc-wait { display: block; margin-top: 2px; font: 500 10.5px/1.3 var(--mono); color: var(--muted); text-transform: none; letter-spacing: 0; }
.work-alt .grade { font-size: 15px; padding: 0 6px; }
.source a { color: var(--ink-2); }
.coffee { margin-top: var(--s7); }
.coffee a { color: var(--ink); text-decoration-color: var(--accent); }
.corr { list-style: none; margin: var(--s4) 0 0; padding: 0; display: grid; gap: var(--s3); }
.corr li { padding: var(--s4); background: var(--surface); border: 1px solid var(--rule); border-radius: 10px; }
.corr .when { display: block; font: 500 12px/1.3 var(--mono); letter-spacing: .1em; text-transform: uppercase; color: var(--muted); margin-bottom: 6px; }
.hero .scale-note a { color: inherit; text-decoration: underline; text-underline-offset: 3px; }
.hero .big:has(.of) { font-size: clamp(48px, 8vw, 76px); }
.hero .big .of { font-size: .45em; color: var(--ink-2); letter-spacing: 0; }
.hero .parts { font: 500 17px/1.5 var(--mono); color: var(--ink-2); }
.hero .parts b { color: var(--ink); font-weight: 700; }
.hero .parts > span { white-space: nowrap; }
.hero .big { font: 800 clamp(30px, 5vw, 44px)/1 var(--display); letter-spacing: .02em; }
/* the score taken apart: one tube per measure, as wide as the points it can add, lit as far as it scored */
.split { display: flex; gap: 6px; max-width: 560px; }
.split .col { display: grid; gap: 3px; min-width: 0; align-content: start; }
.split .bar { height: 12px; border-radius: 6px; background: rgba(255,255,255,.04); box-shadow: inset 0 0 0 1px rgba(255,255,255,.12); overflow: hidden; margin-bottom: 4px; }
.split .bar i { display: block; height: 100%; background: var(--g, var(--accent)); box-shadow: 0 0 10px var(--g, var(--accent)); border-radius: 6px; }
.split .k { font: 500 11px/1.2 var(--mono); letter-spacing: .06em; text-transform: uppercase; color: var(--muted); }
.split .v { font: 700 17px/1.2 var(--mono); color: var(--ink); white-space: nowrap; }
.split .p { font: 500 12px/1.2 var(--mono); color: var(--ink-2); }
.hero .promise { font: 500 16px/1.4 var(--mono); color: var(--ink-2); }
.hero .promise b { color: var(--ink); }
.hero .promise small { display: block; font-size: 12px; color: var(--muted); }
@media (max-width: 560px) { .hero { grid-template-columns: 1fr; gap: var(--s3); } .hero .grade { font-size: 140px; } }

/* league table */
.league { list-style: none; margin: var(--s4) 0 0; padding: 0; border-top: 1px solid var(--rule); }
.league li { display: grid; grid-template-columns: 2.4ch minmax(0, 1fr) auto auto; gap: var(--s4); align-items: center; padding: var(--s4) 0; border-bottom: 1px solid var(--rule); }
.league .rank { font: 600 14px/1 var(--mono); color: var(--muted); }
.league .city { font: 800 30px/1 var(--display); text-transform: uppercase; letter-spacing: .03em; }
.league .sys { display: block; margin-top: 4px; font: 400 13px/1.3 var(--body); color: var(--muted); text-transform: none; letter-spacing: 0; }
.league .gr { font-size: 48px; min-width: 1.2ch; text-align: right; }
.league .sc { font: 500 14px/1 var(--mono); color: var(--ink-2); min-width: 5ch; text-align: right; }
.league li.soon .city { color: #3a4152; }
.league li.soon .sc { color: #3a4152; }
.league a.row { display: contents; text-decoration: none; }
.league .days { grid-column: 2 / -1; display: block; max-width: 340px; margin-top: calc(-1 * var(--s2)); }
.league .days svg { display: block; width: 100%; height: auto; overflow: visible; }
.league li.live:hover .city { text-shadow: 0 0 12px rgba(255,255,255,.35); }
.region { font: 500 12px/1 var(--mono); letter-spacing: .14em; text-transform: uppercase; color: var(--muted); }
.coming { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 220px), 1fr)); gap: var(--s5); margin-top: var(--s4); }
.coming ul { list-style: none; margin: var(--s3) 0 0; padding: 0; display: grid; gap: var(--s2); }
.coming li a { color: var(--ink-2); text-decoration: none; } .coming li a b { color: var(--ink) !important; text-shadow: 0 0 10px rgba(255, 79, 216, .35); }
.coming li a:hover b, .coming li a:focus-visible b { text-decoration: underline; text-underline-offset: 4px; }
.coming li .due { display: block; margin-top: 4px; font: 500 12px/1.3 var(--mono); color: var(--ink-2); }
.coming li { font-size: 14px; color: var(--muted); } .coming li b { font: 800 22px/1 var(--display); text-transform: uppercase; letter-spacing: .03em; color: #4d566a; margin-right: 6px; }

/* superlatives */
.awards { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 250px), 1fr)); gap: var(--s3); margin-top: var(--s4); }
.award { display: grid; grid-template-rows: auto auto 1fr auto; gap: var(--s2); padding: var(--s4); background: var(--surface); border: 1px solid var(--rule); border-radius: 10px; text-decoration: none; min-width: 0; }
.award:hover { border-color: #2b3142; }
.award .what { font: 500 12px/1.3 var(--mono); letter-spacing: .12em; text-transform: uppercase; color: var(--muted); }
.award .who { display: flex; align-items: center; gap: var(--s2); font: 800 28px/1 var(--display); text-transform: uppercase; letter-spacing: .03em; }
.award .val { font: 600 16px/1.35 var(--mono); color: var(--ink); }
.award .val .grade { font-size: 26px; vertical-align: -3px; margin-right: 4px; }
h3.sub { margin-top: var(--s6); }
.award .why { font-size: 13px; color: var(--ink-2); }
.award .go { font: 500 12px/1 var(--mono); color: var(--muted); }
.swatch { width: 10px; height: 26px; border-radius: 3px; background: var(--c); box-shadow: 0 0 8px var(--c), 0 0 2px var(--c); flex: none; }
.swatch.sm { height: 16px; width: 6px; }

/* line cards */
.lines { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 250px), 1fr)); gap: var(--s3); margin-top: var(--s4); }
.lcard { display: grid; grid-template-columns: minmax(0, 1fr) auto; grid-template-areas: "name grade" "spark spark" "stats stats"; gap: var(--s3); padding: var(--s4);
  background: var(--surface); border: 1px solid var(--rule); border-left: 3px solid var(--c); border-radius: 10px; text-decoration: none; min-width: 0; }
.lcard:hover { border-color: #2b3142; border-left-color: var(--c); }
.lcard .name { grid-area: name; display: flex; flex-direction: column; gap: 4px; }
.lcard .name b { font: 800 30px/1 var(--display); text-transform: uppercase; letter-spacing: .03em; }
.lcard .name span { font: 500 13px/1 var(--mono); color: var(--muted); }
.lcard .grade { grid-area: grade; font-size: 64px; align-self: start; }
.lcard svg { width: 100%; height: auto; display: block; }
.lcard svg.strip { grid-area: strip; }
.lcard svg .marks text { font: 500 8.5px/1 var(--mono); fill: var(--muted); letter-spacing: .02em; }
.lcard svg.week { grid-area: week; overflow: visible; }
svg.week text { pointer-events: none; }
svg.week text.g { font: 700 13px/1 var(--display); fill: #05060a; }
svg.week text.dt { font: 500 8.5px/1 var(--mono); fill: var(--muted); letter-spacing: .02em; }
.lcard { grid-template-areas: "name grade" "strip strip" "week week" "stats stats"; }
/* neon city map */
.hero.with-map { grid-template-columns: auto minmax(0, 1fr) minmax(0, 440px); }
.citymap { margin: 0; justify-self: end; width: 100%; }
.citymap svg { display: block; width: 100%; height: auto; max-height: 520px; }
.citymap .hit path { pointer-events: stroke; cursor: pointer; }
.citymap figcaption { font: 500 11px/1.4 var(--mono); color: var(--muted); margin-top: 6px; text-align: right; }
.citymap .t { stroke: var(--l); transition: stroke .35s; }
.citymap.by-grade .t { stroke: var(--g); }
.mapbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: var(--s2) var(--s3); margin-top: var(--s2); }
.mapmode { font: 600 12px/1 var(--mono); letter-spacing: .06em; text-transform: uppercase; color: var(--ink); background: var(--surface-2);
  border: 1px solid #2b3142; border-radius: 999px; padding: 8px 14px; cursor: pointer; }
.mapmode[aria-pressed="true"] { border-color: var(--accent); box-shadow: 0 0 10px rgba(255,79,216,.35); }
.mapkey { display: none; gap: 4px; }
.by-grade .mapkey { display: inline-flex; }
.mapkey i { font: 900 15px/1 var(--display); font-style: normal; color: var(--g); text-shadow: 0 0 6px var(--g); width: 1.2em; text-align: center; }
@media (prefers-reduced-motion: reduce) { .citymap .t { transition: none; } }
@media (max-width: 900px) { .hero.with-map { grid-template-columns: auto minmax(0, 1fr); } .citymap { grid-column: 1 / -1; justify-self: stretch; } .citymap figcaption { text-align: left; } .mapbar { justify-content: flex-start; } }
@media (max-width: 560px) { .hero.with-map { grid-template-columns: minmax(0, 1fr); } }
.lcard dl { grid-area: stats; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--s2); margin: 0; align-items: end; }
.lcard dt { font: 500 11px/1.2 var(--mono); letter-spacing: .08em; text-transform: uppercase; color: var(--muted); }
.lcard dd { margin: 2px 0 0; font: 600 15px/1.2 var(--mono); }
.lcard dd small { display: block; margin-top: 3px; font: 500 11px/1.2 var(--mono); color: var(--muted); }
.lcard .why { grid-area: stats; font-size: 13px; color: var(--muted); }
.lcard .grade.ng { font-size: 40px; }
/* report card */
.rc table { font: 400 13px/1.45 var(--body); table-layout: fixed; }
.rc col.lab { width: 160px; }
@media (max-width: 560px) { .rc col.lab { width: 108px; } }
.rc th, .rc td { text-align: left; white-space: normal; vertical-align: top; min-width: 200px; }
.rc thead th { font: 800 20px/1 var(--display); letter-spacing: .04em; text-transform: uppercase; color: var(--ink); }
.rc thead th a { text-decoration: none; }
.rc tbody th[scope=row] { position: sticky; left: 0; z-index: 1; min-width: 150px; max-width: 170px; background: var(--surface); font: 500 11px/1.35 var(--mono); letter-spacing: .08em; text-transform: uppercase; color: var(--ink-2); }
.rc thead th:first-child { position: sticky; left: 0; z-index: 1; min-width: 150px; }
.rc tr.grp th { position: static; background: var(--surface-2); font: 600 11px/1 var(--mono); letter-spacing: .14em; text-transform: uppercase; color: var(--muted); padding-top: 14px; }
.rc td b { display: block; font: 600 15px/1.3 var(--mono); color: var(--ink); }
.rc .rbar { display: block; height: 4px; margin: 5px 0 2px; max-width: 160px; border-radius: 2px; background: rgba(255,255,255,.06); overflow: hidden; }
.rc .rbar i { display: block; height: 100%; border-radius: 2px; background: var(--accent); box-shadow: 0 0 6px var(--accent); }
.rc td .d { display: block; margin-top: 3px; color: var(--ink-2); }
.rc td .s { display: block; margin-top: 4px; font: 500 11px/1.3 var(--mono); }
.rc td .s a { color: var(--muted); margin-right: 8px; }
.rc .me, .rc thead th.me { background: rgba(255,79,216,.06); }
.rc thead th.me a { color: #fff; text-shadow: 0 0 10px rgba(255,79,216,.7); }
.np-badge { display: inline-block; font: 600 11px/1 var(--mono); letter-spacing: .1em; text-transform: uppercase; color: var(--muted); border: 1px dashed #3a4152; border-radius: 999px; padding: 5px 9px; }
@media (max-width: 560px) {
  .rc th, .rc td { min-width: 165px; }
  .rc tbody th[scope=row], .rc thead th:first-child { min-width: 104px; max-width: 110px; }
}
.rc-cta { display: inline-block; font: 600 14px/1 var(--mono); color: #fff; text-decoration: none; border: 1px solid var(--accent); border-radius: 999px; padding: 12px 18px; box-shadow: 0 0 14px rgba(255,79,216,.35); }
.rc-cta:hover { background: rgba(255,79,216,.12); }
.rc-hint { display: none; font: 500 12px/1 var(--mono); color: var(--muted); margin-top: var(--s3); }
@media (max-width: 760px) { .rc-hint { display: block; } }
.rc-notes { margin-top: var(--s3); font-size: 13px; color: var(--ink-2); max-width: 80ch; }
.rc-notes summary { cursor: pointer; font: 500 12px/1.4 var(--mono); color: var(--muted); }
.rc-notes li { margin-top: 6px; }
.rc-line dd .d { display: block; color: var(--ink-2); font-size: 13px; }
.rc-line dd .np-badge { margin-top: 2px; }
.lcard .name b.long { font-size: 24px; }
.local { margin: var(--s2) 0 0; font: 500 22px/1.2 "Hiragino Sans", "Noto Sans JP", "Yu Gothic", sans-serif; color: var(--ink-2); letter-spacing: .08em; }
/* systems with many lines: compact rows on phones so the list stays scannable */
@media (max-width: 560px) {
  .lines.many { gap: var(--s2); }
  .many-lines .graph-note { display: none; }
  .lines.many .lcard { padding: var(--s3) var(--s4); gap: var(--s2) var(--s3); grid-template-areas: "name grade" "stats grade" "strip strip" "week week"; }
  .lines.many .lcard .name b { font-size: 24px; }
  .lines.many .lcard .grade { font-size: 46px; align-self: center; }
}

/* tables */
.tbl { overflow-x: auto; margin-top: var(--s4); border: 1px solid var(--rule); border-radius: 10px; }
table { width: 100%; border-collapse: collapse; font: 400 14px/1.4 var(--mono); }
th, td { padding: 10px 12px; text-align: right; border-bottom: 1px solid var(--rule); white-space: nowrap; font-variant-numeric: tabular-nums; }
th { font: 500 11px/1.2 var(--mono); letter-spacing: .1em; text-transform: uppercase; color: var(--muted); background: var(--surface); }
th:first-child, td:first-child { text-align: left; }
tr:last-child td { border-bottom: 0; }
td .grade { font-size: 22px; }

/* chart */
.chart { margin-top: var(--s4); padding: var(--s4); background: var(--surface); border: 1px solid var(--rule); border-radius: 10px; }
.chart { overflow-x: auto; }
.chart svg { display: block; width: 100%; min-width: 560px; height: auto; overflow: visible; }
.chart.wide svg.wholeday { min-width: 980px; }
.legend { display: flex; flex-wrap: wrap; gap: var(--s2) var(--s5); font: 500 12px/1.2 var(--mono); color: var(--ink-2); margin-bottom: var(--s3); }
.legend i { display: inline-block; width: 12px; height: 12px; border-radius: 3px; margin-right: 6px; vertical-align: -1px; }
.tabs { display: flex; flex-wrap: wrap; gap: var(--s2); margin-top: var(--s4); }
.tabs button { font: 500 13px/1 var(--mono); color: var(--ink-2); background: transparent; border: 1px solid var(--rule); border-radius: 999px; padding: 8px 12px; cursor: pointer; }
.tabs button[aria-pressed="true"] { color: #fff; border-color: #c9ced9; }
abbr.gloss { text-decoration: underline dotted; text-underline-offset: 3px; cursor: help; }
.tip { position: fixed; pointer-events: none; z-index: 9; max-width: min(320px, calc(100vw - 16px)); padding: 8px 10px; background: #0b0d14; border: 1px solid #2b3142; border-radius: 8px; font: 500 12px/1.4 var(--mono); color: var(--ink); opacity: 0; transition: opacity .12s; }

/* incidents */
.incidents { display: grid; gap: var(--s2); margin-top: var(--s4); }
.inc { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: var(--s3); align-items: center; padding: var(--s3) var(--s4); background: var(--surface); border: 1px solid var(--rule); border-radius: 10px; text-decoration: none; }
.inc:hover { border-color: #2b3142; }
.inc .k { font: 600 11px/1 var(--mono); letter-spacing: .1em; text-transform: uppercase; padding: 5px 8px; border-radius: 999px; border: 1px solid currentColor; }
.inc .k.gap { color: #ff9a3a; } .inc .k.bunch { color: #b98cff; }
.inc .t { min-width: 0; } .inc .t b { display: block; font-weight: 600; } .inc .t span { font-size: 13px; color: var(--ink-2); }
.inc .v { font: 600 15px/1 var(--mono); text-align: right; }
.inc .v small { display: block; margin-top: 4px; font: 500 11px/1.2 var(--mono); color: var(--muted); }
@media (max-width: 560px) { .inc { grid-template-columns: minmax(0, 1fr) auto; } .inc .k { grid-column: 1 / -1; justify-self: start; } }

/* receipt */
.receipt { margin-top: var(--s5); padding: var(--s5); background: var(--surface); border: 1px dashed #2b3142; border-radius: 12px; font-family: var(--mono); }
.receipt dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: var(--s2) var(--s5); margin: 0; }
.receipt dt { color: var(--muted); font-size: 13px; } .receipt dd { margin: 0; font-size: 14px; }
@media (max-width: 560px) { .receipt dl { grid-template-columns: 1fr; gap: 2px; } .receipt dd { margin-bottom: var(--s2); } }
.snap { font: 400 12.5px/1.5 var(--mono); }
.snap td, .snap th { text-align: left; }
.hl { color: #ffd23a; }
.prose { max-width: 68ch; } .prose p, .prose li { color: var(--ink-2); } .prose h3 { margin-top: var(--s6); }
.prose code { font: 500 13px var(--mono); color: var(--ink); }
.cuts { display: flex; flex-wrap: wrap; gap: var(--s4); margin-top: var(--s3); }
.cuts div { font: 600 14px/1 var(--mono); } .cuts .grade { font-size: 30px; margin-right: 6px; vertical-align: -6px; }
footer { margin-top: var(--s8); padding-top: var(--s5); border-top: 1px solid var(--rule); font: 400 12.5px/1.6 var(--mono); color: var(--muted); display: grid; gap: var(--s2); }
@media (prefers-reduced-motion: reduce) { * { transition: none !important; } }
"""

FONTS = '<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>' \
        '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Big+Shoulders+Display:wght@700;800;900&family=IBM+Plex+Mono:wght@400;500;600;700&family=IBM+Plex+Sans:wght@400;600&display=swap">'

TIP_JS = r"""<script>
(() => {
  const L = window.TT_L || {};
  const tip = document.createElement('div'); tip.className = 'tip'; tip.setAttribute('role', 'status'); document.body.appendChild(tip);
  const show = (e, el) => { tip.innerHTML = el.dataset.tip; tip.style.opacity = 1; const x = Math.min(innerWidth - tip.offsetWidth - 8, e.clientX + 14); tip.style.left = x + 'px'; tip.style.top = (e.clientY - tip.offsetHeight - 12) + 'px'; };
  document.addEventListener('pointermove', e => { const el = e.target.closest('[data-tip]'); if (el) show(e, el); else tip.style.opacity = 0; });
  document.addEventListener('focusin', e => { const el = e.target.closest('[data-tip]'); if (el) { const r = el.getBoundingClientRect(); show({ clientX: r.left, clientY: r.top }, el); } });
  document.addEventListener('focusout', () => tip.style.opacity = 0);
  document.addEventListener('click', e => { const el = e.target.closest('abbr[data-tip]'); if (el) { const r = el.getBoundingClientRect(); show({ clientX: r.left, clientY: r.top }, el); } else if (!e.target.closest('[data-tip]')) tip.style.opacity = 0; });
  document.querySelectorAll('.mapmode').forEach(b => b.addEventListener('click', () => {
    const on = b.closest('figure').classList.toggle('by-grade'); b.setAttribute('aria-pressed', String(on));
    b.textContent = on ? L.byLine : L.byGrade;
  }));
  // US units: the site is metric with a 24-hour clock; this button switches times to 12-hour and km to miles
  let US = false; try { US = localStorage.getItem('ttUnits') === 'us'; } catch (e) {}
  const to12 = s => s.replace(/\b([01]?\d|2[0-3]):([0-5]\d)(:[0-5]\d)?\b/g, (m, h, mi, se) => `${(+h % 12) || 12}:${mi}${se || ''} ${+h < 12 ? 'am' : 'pm'}`);
  const toMi = s => s.replace(/(\d+(?:\.\d+)?)\s?km\b/g, (m, v) => `${Math.round(v * 0.621371)} miles`);
  const usify = s => toMi(to12(s));
  const applyUS = () => {
    const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) { const t = usify(n.nodeValue); if (t !== n.nodeValue) n.nodeValue = t; }
    document.querySelectorAll('[data-tip]').forEach(el => { el.dataset.tip = usify(el.dataset.tip); });
  };
  if (US) applyUS();
  // a short note at the bottom of the screen when the units change
  const toast = msg => {
    const t = document.createElement('div'); t.className = 'toast'; t.setAttribute('role', 'status'); t.textContent = msg;
    document.body.appendChild(t); requestAnimationFrame(() => t.classList.add('on'));
    setTimeout(() => { t.classList.remove('on'); setTimeout(() => t.remove(), 600); }, 3600);
  };
  try { if (sessionStorage.getItem('ttToast')) { toast(sessionStorage.getItem('ttToast')); sessionStorage.removeItem('ttToast'); } } catch (e) {}
  // switching to US units plays the opening of the Star-Spangled Banner ("O-oh say can you see"), in B-flat
  const anthem = () => {
    try {
      const ac = new (window.AudioContext || window.webkitAudioContext)(), q = .42;
      const notes = [[349.23, .75 * q], [293.66, .25 * q], [233.08, q], [293.66, q], [349.23, q], [466.16, 2 * q]];
      let t = ac.currentTime + .05;
      notes.forEach(([f, d]) => {
        const o = ac.createOscillator(), g = ac.createGain();
        o.type = 'triangle'; o.frequency.value = f;
        g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(.22, t + .02); g.gain.setValueAtTime(.22, t + d * .8); g.gain.linearRampToValueAtTime(0, t + d * .98);
        o.connect(g).connect(ac.destination); o.start(t); o.stop(t + d);
        t += d;
      });
      setTimeout(() => ac.close(), (t - ac.currentTime + .3) * 1000);
    } catch (e) {}
  };
  document.querySelectorAll('button.units').forEach(b => {
    b.setAttribute('aria-pressed', String(US));
    b.addEventListener('click', () => {
      try { localStorage.setItem('ttUnits', US ? 'metric' : 'us'); } catch (e) {}
      if (US) {                                      // back to metric: redraw from the page as published
        try { sessionStorage.setItem('ttToast', L.toastOff); } catch (e) {}
        location.reload(); return;
      }
      US = true; applyUS(); anthem(); toast(L.toastOn);
      document.querySelectorAll('button.units').forEach(x => x.setAttribute('aria-pressed', 'true'));
      document.querySelectorAll('.status[data-next]').forEach(st => st.dispatchEvent(new Event('units')));
    });
  });
  document.querySelectorAll('.status[data-next]').forEach(st => {
    const built = new Date(st.dataset.built), next = new Date(st.dataset.next);
    const when = d => d.toLocaleString(L.locale || [], Object.assign(L.locale ? { month: 'numeric', day: 'numeric' } : {},
                                         { weekday: 'short', hour: US ? 'numeric' : '2-digit', minute: '2-digit', hourCycle: US ? 'h12' : 'h23' }));
    const upd = () => { st.querySelector('.st-upd').innerHTML = `${L.updated} <b>${when(built)}</b>`; };
    upd(); st.addEventListener('units', upd);
    const nx = st.querySelector('.st-next');
    const tick = () => {
      const ms = next - Date.now();
      if (ms > 0) {
        const m = Math.ceil(ms / 60000), h = Math.floor(m / 60);
        nx.innerHTML = `${L.next} <b>${h ? h + L.h : ''}${m % 60}${L.m}</b>`;
      } else {
        nx.innerHTML = ms > -90 * 60000 ? L.updating : L.late;
      }
    };
    tick(); setInterval(tick, 30000);
  });
  document.querySelectorAll('[data-tabs]').forEach(g => {
    const btns = g.querySelectorAll('button'), panes = document.querySelectorAll(`[data-pane="${g.dataset.tabs}"]`);
    btns.forEach((b, i) => b.addEventListener('click', () => { btns.forEach(x => x.setAttribute('aria-pressed', String(x === b))); panes.forEach((p, j) => p.hidden = j !== i); }));
  });
})();
</script>"""


GENERAL_NOTICE = 'Timetable Test is not affiliated with or endorsed by any transit agency, railway, metro, subway, underground, U-Bahn, monorail, funicular or other conveyance upon rails, existing or hypothetical, on this planet or any other. Grades are opinions derived from public data by a fixed, published formula, and are provided "as is," without warranty of any kind, express or implied, including without limitation any warranty of merchantability, fitness for a particular commute, or that your train will come. Headings in this notice are for convenience only and shall not be construed to mean anything at all. Should any provision herein be found unenforceable, the remaining provisions shall continue in full force and effect, much like a slow zone.'


ICON = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='7' fill='%231b1512'/%3E%3Cpath d='M16 4c-3 0-4 3-4.6 6.5C10.6 14.6 7 17.5 7 21.5 7 26 11 29 16 29s9-3 9-7.5c0-4-3.6-6.9-4.4-11C20 7 19 4 16 4z' fill='none' stroke='%234fe07a' stroke-width='2'/%3E%3Ccircle cx='16' cy='21.5' r='3.6' fill='none' stroke='%23ff9a3c' stroke-width='2'/%3E%3C/svg%3E"


def share_tags(title, desc, ctx, cities):
    """Link previews: a city's own card on its pages, the lineup card everywhere else."""
    base, stamp_ = ctx.get("base"), ctx.get("og_stamp", "")
    if not base or not ctx.get("og"):
        return ""
    name = cities[0].CITY["slug"] if len(cities) == 1 and cities[0].CITY["slug"] in ctx["og"] else "home"
    img = f"{base}/og/{name}.png?v={stamp_}"
    return (f'<meta property="og:type" content="website"><meta property="og:site_name" content="Timetable Test">'
            f'<meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(desc)}">'
            f'<meta property="og:image" content="{esc(img)}"><meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">'
            f'<meta name="twitter:card" content="summary_large_image"><meta name="twitter:image" content="{esc(img)}">')


KOFI = "https://ko-fi.com/jusco"
NIGHTLY = (5, 30)          # the nightly job's start, Chicago time (deploy/setup.sh)


def next_update(now_utc):
    """The next nightly update after now, as a UTC datetime."""
    chi = ZoneInfo("America/Chicago")
    t = now_utc.astimezone(chi)
    nxt = t.replace(hour=NIGHTLY[0], minute=NIGHTLY[1], second=0, microsecond=0)
    if nxt <= t:
        nxt = (t + datetime.timedelta(days=1)).replace(hour=NIGHTLY[0], minute=NIGHTLY[1], second=0, microsecond=0)
    return nxt.astimezone(datetime.timezone.utc)


def status_line(ctx, cities):
    """Data through <day> · updated <time> · next update in <countdown>. Times and the countdown are filled in by
    the visitor's browser in their own time zone; without script the line still says what the data covers."""
    if not ctx.get("through"):
        return ""
    th = ctx["through"].get(cities[0].CITY["id"]) if len(cities) == 1 else None
    th = th or max(ctx["through"].values())
    tip = tr("Grades only use finished days. Each morning at 5:30 Chicago time, the day before is added and the site is rebuilt. "
             "Each system's day runs 3:00 to 3:00 in its own time zone.",
             "評価に使うのは、終わった日のデータだけです。毎朝シカゴ時間の5時30分に前日分を追加し、サイトを更新します。"
             "各都市の1日は、現地時間の3時から翌3時までです。")
    through = tr(f'Data through <b>{esc(day_label(th))}</b>', f'<b>{esc(day_label(th))}</b>までのデータ')
    units = ("" if i18n.ja() else           # 12-hour times read oddly in Japanese, so the Japanese site has no US units button
             '<button type="button" class="units" aria-pressed="false" title="Switch to 12-hour times and miles">US units</button>')
    return (f'<p class="status" data-built="{ctx["built"]}" data-next="{ctx["next"]}"><span>{through}</span>'
            f'<span class="st-upd"></span><span class="st-next"></span>'
            f'<abbr class="gloss q" tabindex="0" data-tip="{esc(tip)}">?</abbr>{units}</p>')


def js_words():
    """The words the page script writes, in the page's language."""
    if i18n.ja():
        w = {"locale": "ja-JP", "updated": "更新：", "next": "次回更新まで", "h": "時間", "m": "分",
             "updating": "<b>更新中です</b>。数分後に再読み込みしてください", "late": "<b>更新が遅れています</b>",
             "byGrade": "評価で色分け", "byLine": "路線色で表示", "toastOn": "", "toastOff": ""}
    else:
        w = {"locale": "", "updated": "Updated", "next": "Next update in", "h": "h ", "m": "m",
             "updating": "<b>Updating now</b>, reload in a few minutes", "late": "<b>Update running late</b>",
             "byGrade": "Color by grade", "byLine": "Color by line",
             "toastOn": "Units of measurement have been converted to America mode.", "toastOff": "Back to metric, like the rest of the world."}
    return "<script>window.TT_L=" + json.dumps(w, ensure_ascii=False).replace("</", "<\\/") + "</script>"


def lang_switch(rel, path):
    """EN / 日本語, linking to the same page in the other language."""
    if not path:
        return ""
    if i18n.ja():
        return f'<a class="lang" href="{rel}../{path}" hreflang="en" lang="en">EN</a>'
    return f'<a class="lang" href="{rel}ja/{path}" hreflang="ja" lang="ja">日本語</a>'


def tidy_text(t):
    """An agency's alert text, tidied: no space before a period or comma, and 'Av -bound' as 'Av-bound'. Words unchanged."""
    t = re.sub(r"\s+", " ", t or "").strip()
    t = re.sub(r"\s+([.,!?:])(?=\s|$)", r"\1", t)
    return re.sub(r"\s+-bound\b", "-bound", t)


def ja_notice(C):
    """The notice ODPT requires, in its own words, on its own line under a city's data notice."""
    t = C.get("attribution_notice_ja")
    return f'<span class="ja-notice" lang="ja">{esc(t)}</span>' if t else ""


def page(title, body, rel, ctx, crumbs=(), desc="", cities=(), updated=None, path=""):
    sample = ('<div class="sample">' + tr("Sample data · made up to preview the design · not real transit performance",
                                          "サンプルデータ・デザイン確認用の架空の数字・実際の運行成績ではありません") + '</div>') if ctx["sample"] else ""
    attrib = "".join(f"<div>{'<b>' + esc(c.CITY['attribution_label']) + '.</b> ' if c.CITY.get('attribution_label') else ''}{esc(c.CITY['attribution'])}"
                     f"{' ' + c.CITY['notice_html'] if c.CITY.get('notice_html') else ''}"
                     f"{ja_notice(c.CITY)}</div>" for c in cities)
    cr = "".join(f'<a href="{rel}{href}">{esc(t)}</a>' if href is not None else f'<span>{esc(t)}</span>' for t, href in crumbs)
    base = ctx.get("base", "")
    alt = (f'<link rel="alternate" hreflang="en" href="{base}/{path}"><link rel="alternate" hreflang="ja" href="{base}/ja/{path}">'
           if base and path else "")
    foot = tr(f'Timetable Test grades each system against its own published schedule. <a href="{rel}how.html">How we know</a> · '
              f'<a href="{rel}report-card.html">Report card</a> · <a href="{rel}week.html">Weekly summary</a> · <a href="{rel}better-service.html">Ask for better service</a> · <a href="{rel}corrections.html">Corrections</a> · <a href="{KOFI}">Buy me a coffee</a>',
              f'Timetable Testは、各鉄道を自ら公表した時刻表と比べて評価しています。<a href="{rel}how.html">評価の根拠</a>・'
              f'<a href="{rel}report-card.html">成績表</a>・<a href="{rel}week.html">週のまとめ</a>・<a href="{rel}better-service.html">改善を求める</a>・<a href="{rel}corrections.html">訂正</a>・<a href="{KOFI}">コーヒーをおごる</a>')
    upd = tr(f"Updated {esc(updated or ctx['updated'])}. A neon-avocado.com project.",
             f"更新：{esc(updated or ctx['updated'])}。neon-avocado.comのプロジェクトです。")
    return f"""<!doctype html><html lang="{i18n.LANG}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{esc(title)}</title><meta name="description" content="{esc(desc)}"><link rel="icon" href="{ICON}">{alt}<link rel="alternate" type="application/rss+xml" title="Timetable Test" href="{rel}feed.xml">
{share_tags(title, desc or tr("Rail systems graded against their own published timetables.", "鉄道を、自ら公表した時刻表と比べて評価します。"), ctx, cities)}{FONTS}<style>{CSS}{speakup.ASK_CSS if 'ask-box' in body else ''}</style></head>
<body>{sample}<div class="wrap">
<header class="top"><a class="mark" href="{rel}index.html">Timetable <span>Test</span></a><nav class="crumbs" aria-label="Breadcrumb">{cr}{lang_switch(rel, path)}</nav></header>
{status_line(ctx, cities)}<main>{body}</main>
<footer><div>{foot}</div>
{attrib}<div><b>Generally.</b> {esc(GENERAL_NOTICE)}</div>
<div>{upd}</div></footer>
</div>{js_words()}{TIP_JS}{speakup.ASK_JS if 'ask-box' in body else ''}</body></html>"""


# ---------- small charts ----------
_KNOWN_WORK = None


def known_work():
    """Planned work added by hand from an agency's own announcement (tt/data/work.json), for days before its planned
    work alerts were recorded. Each entry links to the announcement."""
    global _KNOWN_WORK
    if _KNOWN_WORK is None:
        try:
            _KNOWN_WORK = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "work.json"), encoding="utf-8"))
        except (OSError, ValueError):
            _KNOWN_WORK = []
    return _KNOWN_WORK


def work_on(d, lid):
    """Planned work on this line on this day: what the agency posted, plus any added by hand from its announcement."""
    out = list(d["lines"].get(lid, {}).get("work") or [])
    if lid in d["lines"]:
        ids = {w.get("id") for w in out}
        out += [w for w in known_work() if w["city"] == d.get("city") and lid in w["lines"]
                and w["from"] <= d["date"] <= w["to"] and w["id"] not in ids]
    return out


def _day_type(iso):
    wd = datetime.date.fromisoformat(iso).weekday()
    return "sat" if wd == 5 else "sun" if wd == 6 else "wk"


def work_section(C, days, week, lid, m, pending):
    """The planned work on a line this week: what was posted, whether the agency changed its timetable for it, and the
    grade without those days. The real grade always counts every day. This is shown next to it, never instead of it."""
    wdays = [d for d in week if work_on(d, lid) and lid in d["lines"]]
    if not wdays:
        return ""
    ag = esc(field(C, "agency_short"))
    posted = {}
    for d in wdays:
        for a in work_on(d, lid):
            e = posted.setdefault(a.get("id") or a.get("headline"), [d["date"], d["date"], a])
            e[1] = d["date"]
    def span(a, b):
        return day_label(a) if a == b else tr(f"{day_label(a)} to {day_label(b)}", f"{day_label(a)}〜{day_label(b)}")
    src = lambda w: f' <a href="{esc(w["source"])}">{tr("source", "出典")}</a>' if w.get("source") else ""
    rows = "".join(f"<tr><td>{span(a, b)}</td><td style='text-align:left;white-space:normal'>{esc(tidy_text(w.get('headline_ja') if i18n.ja() and w.get('headline_ja') else w.get('headline') or ''))}{src(w)}</td>"
                   f"<td style='text-align:left'>{esc(w.get('impact_ja') if i18n.ja() and w.get('impact_ja') else report.impact(w.get('impact') or ''))}</td></tr>"
                   for a, b, w in sorted(posted.values(), key=lambda e: e[0]))
    # did the timetable change? each work day against days of the same kind without work: the number of trips, and
    # the trains scheduled at each station, so a reroute that keeps the same number of trips (Pink Line to Racine) counts
    base = {}
    for d in days:
        L_ = d["lines"].get(lid)
        if L_ and not work_on(d, lid) and L_.get("sched_trips"):
            base.setdefault(_day_type(d["date"]), []).append(L_)
    ratios, rerouted = [], False
    for d in wdays:
        b, L_ = base.get(_day_type(d["date"])), d["lines"][lid]
        if not b or not L_.get("sched_trips"):
            continue
        ratios.append(L_["sched_trips"] / statistics.median(x["sched_trips"] for x in b))
        stations = set(L_.get("by_station", {})) | {st for x in b for st in x.get("by_station", {})}
        for st in stations:
            usual = statistics.median(x.get("by_station", {}).get(st, [0])[0] for x in b)
            now_ = L_.get("by_station", {}).get(st, [0])[0]
            if abs(now_ - usual) > max(4, .1 * usual):
                rerouted = True
                break
    verdict = None                                  # was the published timetable changed for the work?
    if not ratios:
        tt_line = tr(f"There aren't enough days without work yet to tell whether {ag}'s timetable was changed for it.",
                     f"工事のない日がまだ少ないため、{ag}の時刻表が工事に合わせて変更されたかどうかは、まだ判断できません。")
    else:
        r = statistics.mean(ratios)
        if r < .97:
            verdict = True
            tt_line = tr(f"{ag}'s timetable had about {pct(1 - r, 0)} fewer trips on these days than on days without work, and trip planners "
                         "using it showed the reduced service. The grade compares the line with that timetable.",
                         f"これらの日の{ag}の時刻表は、工事のない日より運行本数が約{pct(1 - r, 0)}少なく、時刻表を使う経路検索にも減った運行が表示されていました。"
                         "評価は、その時刻表と比べています。")
        elif r > 1.03:
            verdict = True
            tt_line = tr(f"{ag}'s timetable had about {pct(r - 1, 0)} more trips on these days than on days without work. The grade compares "
                         "the line with that timetable.",
                         f"これらの日の{ag}の時刻表は、工事のない日より運行本数が約{pct(r - 1, 0)}多くなっていました。評価は、その時刻表と比べています。")
        elif rerouted:
            verdict = True
            tt_line = tr(f"{ag}'s timetable was changed for the work, with trains scheduled at different stations, and trip planners using it "
                         "showed the changed service. The grade compares the line with that timetable.",
                         f"{ag}の時刻表は工事に合わせて変更され、停車駅が変わっていました。時刻表を使う経路検索にも変更後の運行が表示されていました。"
                         "評価は、その時刻表と比べています。")
        else:
            verdict = False
            tt_line = tr(f"{ag}'s timetable was not changed for the work, so trip planners using it showed the regular service. The grade "
                         "compares the line with that regular timetable.",
                         f"{ag}の時刻表は工事に合わせて変更されていなかったため、時刻表を使う経路検索には通常の運行が表示されていました。"
                         "評価は、その通常の時刻表と比べています。")
    tag = ("" if verdict is None else
           f'<span class="verdict {"ok" if verdict else "no"}">{tr("Timetable changed", "時刻表の変更あり") if verdict else tr("Timetable unchanged", "時刻表の変更なし")}</span> ')
    alt = ""
    if m["score"] is not None and not pending:
        rest = [d for d in week if not work_on(d, lid)]
        mw = measures(rest, lid) if rest else None
        n = len(wdays)
        if not rest:
            alt = tr("Every day this week had planned work, so there's nothing to compare it with.",
                     "今週は毎日工事があったため、比べられる日がありません。")
        elif mw["score"] is not None:
            g0, g1 = m["grade"], mw["grade"]
            alt = tr(f"Without the {n} day{'s' if n != 1 else ''} with planned work: <span class='grade' style='--g:{GRADE_COLOR[g1]}'>{g1}</span> {mw['score']:.1f}. "
                     f"With every day, as graded: <span class='grade' style='--g:{GRADE_COLOR[g0]}'>{g0}</span> {m['score']:.1f}.",
                     f"工事のあった{n}日を除くと：<span class='grade' style='--g:{GRADE_COLOR[g1]}'>{g1}</span> {mw['score']:.1f}点。"
                     f"全日を含む評価：<span class='grade' style='--g:{GRADE_COLOR[g0]}'>{g0}</span> {m['score']:.1f}点。")
    alt_html = f'<p class="work-alt">{alt}</p>' if alt else ""
    lede = tr(f"Planned work {ag} posted on this line this week, also shown as stripes on the day blocks. These days count toward the "
              "grade like any other. Below the list: whether the published timetable was changed for the work.",
              f"今週{ag}がこの路線で告知した計画工事（日ごとの評価にも縞模様で表示）。これらの日も他の日と同じく評価に数えます。"
              "一覧の下に、公表された時刻表が工事に合わせて変更されたかどうかを示します。")
    return (f'<section><h2>{tr("Planned work", "計画工事")}</h2><p class="lede">{lede}</p>'
            f'<div class="tbl"><table><thead><tr><th>{tr("Days", "期間")}</th><th style="text-align:left">{tr("Work", "内容")}</th><th style="text-align:left">{tr("Impact", "影響")}</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div><p>{tag}{tt_line}</p>{alt_html}</section>')


def week_blocks(week, lid, pending=False):
    """One line's last seven days as grade blocks."""
    items = []
    for d in week:
        if lid not in d["lines"]:
            items.append((d["date"], None, None, None))
            continue
        dm = measures([d], lid)
        items.append((d["date"], None if pending else dm["score"], dm["grade"], dm["delivered"], bool(work_on(d, lid))))
    return blocks_svg(items, f"wk-{lid}")


def city_week_blocks(city, week):
    """A whole city's last seven days as grade blocks, for the home lineup."""
    items = []
    for d in week:
        per = {L["id"]: measures([d], L["id"]) for L in city.LINES}
        sc = city_grade(per)
        items.append((d["date"], sc, grade(sc), city_parts(per)[0]))
    return blocks_svg(items, f"wk-{city.CITY['id']}", "city")


def blocks_svg(items, fid, cls=""):
    """The week at a glance, like an uptime chart: one block per day in that day's grade color, letter inside, date
    (month.day) under it. items: (date, score or None, grade, share of trains that ran), oldest first. Empty
    outlines for days not collected yet; grey blocks for days with no grade (before the first grade, or not scheduled)."""
    W, H, n, gap = 240, 22, WINDOW, 4
    bw = (W - gap * (n - 1)) / n
    items = items[-n:]
    out, labels = [], []
    for i in range(n):
        x = i * (bw + gap)
        it = items[i - (n - len(items))] if i >= n - len(items) else None
        if it is None:
            out.append(f'<rect x="{x + .5:.1f}" y=".5" width="{bw - 1:.1f}" height="{H - 1}" rx="3" fill="none" stroke="#2a3040" data-tip="{tr("Not collected yet", "未収集")}"/>')
            continue
        date, sc, g, ran, *more = it
        work = bool(more and more[0])
        labels.append(f'<text class="dt" x="{x + bw / 2:.1f}" y="{H + 12}" text-anchor="middle">{date[5:].replace("-", ".")}</text>')
        if ran is None:
            out.append(f'<rect x="{x + .5:.1f}" y=".5" width="{bw - 1:.1f}" height="{H - 1}" rx="3" fill="none" stroke="#2a3040" data-tip="{esc(f"<b>{day_label(date)}</b><br>" + tr("Not scheduled", "運行予定なし"))}"/>')
            continue
        g = "–" if sc is None else g
        tip = (f"<b>{day_label(date)}</b><br>" + ("" if g == "–" else tr(f"Grade {g}, {sc:.0f}/100<br>", f"評価 {g}・{sc:.0f}点<br>"))
               + tr(f"{pct(ran)} of trains ran", f"運行率 {pct(ran)}") + (tr("<br>Planned work posted", "<br>計画工事あり") if work else ""))
        stripes = f'<rect x="{x:.1f}" y="{H - 6}" width="{bw:.1f}" height="6" fill="url(#{fid}-w)"/>' if work else ""
        out.append(f'<g data-tip="{esc(tip)}"><rect x="{x:.1f}" y="0" width="{bw:.1f}" height="{H}" rx="3" fill="{GRADE_COLOR[g]}" opacity="{.35 if g == "–" else .9}"/>'
                   f'{stripes}<text class="g" x="{x + bw / 2:.1f}" y="{H / 2 + 2.5 if work else H / 2 + 4.5:.1f}" text-anchor="middle">{"" if g == "–" else g}</text></g>')
    said = ", ".join(f"{day_label(d, short=True)} {g if sc is not None else '–'}" for d, sc, g, r, *_ in items if r is not None)
    return (f'<svg class="week{" " + cls if cls else ""}" viewBox="0 0 {W} {H + 15}" role="img" aria-label="{tr("Grade each day, last seven days", "直近7日間の日ごとの評価")}: {esc(said)}">'
            f'<filter id="{fid}" x="-10%" y="-40%" width="120%" height="180%"><feGaussianBlur stdDeviation="2"/></filter>'
            f'<pattern id="{fid}-w" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="2" height="4" fill="#06070b" fill-opacity=".7"/></pattern>'
            f'<g filter="url(#{fid})" opacity=".5">{"".join(o for o in out if "<g" in o)}</g>{"".join(out)}{"".join(labels)}</svg>')


def hour_chart(day, lid, color, tz):
    """Trains per hour past the line's busiest station: scheduled (outline) vs seen (filled)."""
    L = day["lines"][lid]
    hours = {int(k): v for k, v in L["hours"].items()}
    if not hours:
        return f'<p class="muted">{tr("No trains scheduled.", "運行予定はありません。")}</p>'
    hs = list(range(3, 27))
    top = max(max(v) for v in hours.values()) or 1
    top = ((top + 9) // 10) * 10
    W, H, l, r, t, b = 720, 240, 34, 8, 10, 26
    bw = (W - l - r) / len(hs)
    Y = lambda v: t + (H - t - b) * (1 - v / top)
    parts = []
    for v in range(0, top + 1, max(5, top // 4 // 5 * 5 or 5)):
        parts.append(f'<line x1="{l}" x2="{W - r}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" stroke="#1b1f2b"/><text x="{l - 6}" y="{Y(v) + 4:.1f}" text-anchor="end" fill="#6e7789" font-size="11" font-family="IBM Plex Mono, monospace">{v}</text>')
    for i, h in enumerate(hs):
        sch, seen = hours.get(h, [0, 0])
        x = l + i * bw + 2
        ww = bw - 4
        lab = clock(day["date"], h * 3600, tz)
        tip = esc(f"<b>{lab}</b><br>" + tr(f"Scheduled: {sch}<br>Seen: {seen}", f"予定：{sch}<br>確認：{seen}")
                  + (tr(f"<br>Missing: {sch - seen}", f"<br>欠落：{sch - seen}") if sch > seen else ""))
        parts.append(f'<g data-tip="{tip}" tabindex="0">')
        parts.append(f'<rect x="{l + i * bw:.1f}" y="{t}" width="{bw:.1f}" height="{H - t - b}" fill="transparent"/>')
        if sch:
            parts.append(f'<rect x="{x:.1f}" y="{Y(sch):.1f}" width="{ww:.1f}" height="{max(0, Y(0) - Y(sch)):.1f}" rx="3" fill="none" stroke="#5a6274" stroke-width="1.5" stroke-dasharray="3 2"/>')
        if seen:
            inset = 3
            parts.append(f'<rect x="{x + inset:.1f}" y="{Y(seen):.1f}" width="{max(1, ww - 2 * inset):.1f}" height="{max(0, Y(0) - Y(seen)):.1f}" rx="3" fill="{color}" opacity=".9"/>')
        parts.append('</g>')
        if h % 3 == 0:
            parts.append(f'<text x="{l + (i + .5) * bw:.1f}" y="{H - 8}" text-anchor="middle" fill="#6e7789" font-size="11" font-family="IBM Plex Mono, monospace">{clock(day["date"], h * 3600, tz).replace(":00", "")}</text>')
    return f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{tr("Trains per hour, scheduled and seen", "時間ごとの予定本数と確認本数")}: {esc(L["ref_name"])}">{"".join(parts)}</svg>'


def whole_day(day, lid, color, tz):
    """The whole service day at the line's busiest station, 3:00 to 3:00: every scheduled train above, every train
    seen below, one block per direction. Missed trains are red, long waits shaded, time we weren't recording hatched."""
    import bisect
    strips = day["lines"].get(lid, {}).get("day_strip")
    if not strips:
        return f'<p class="muted">{tr("Not available for this day.", "この日のデータはありません。")}</p>'
    day0 = CITY_DAY0
    W, l, r, block = 1440, 104, 12, 112
    H = 26 + block * len(strips) + 22
    X = lambda s: l + (W - l - r) * (s - day0) / 86400
    di = day["date"]
    parts = ['<defs><pattern id="nr" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
             '<line x1="0" y1="0" x2="0" y2="6" stroke="#3a4152" stroke-width="2"/></pattern></defs>']
    for h in range(25):                                         # hour lines, labels every 3 hours
        x = X(day0 + h * 3600)
        parts.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="18" y2="{H - 22}" stroke="#141823"/>')
        if h % 3 == 0:
            parts.append(f'<text x="{x:.1f}" y="{H - 6}" text-anchor="middle" fill="#6e7789" font-size="13" font-family="IBM Plex Mono, monospace">{clock(di, day0 + h * 3600, tz)}</text>')
    for a, b in day.get("uncovered", []):
        if b - a >= 120:
            parts.append(f'<rect x="{X(a):.1f}" y="18" width="{max(1.5, X(b) - X(a)):.1f}" height="{H - 40}" fill="url(#nr)" opacity=".55"/>')
    for k, s in enumerate(strips):
        top = 26 + k * block
        ys, yo = top + 34, top + 78                             # scheduled row, seen row
        sch, ran = s["sched"], set(s["ran"])
        seen = [t for t, _ in s["seen"]]
        parts.append(f'<text x="{l}" y="{top + 8}" fill="#e9ecf3" font-size="14" font-weight="600" font-family="IBM Plex Mono, monospace">'
                     f'{esc(tr("Toward " + s["toward"], s["toward"] + "方面"))}</text>')
        parts.append(f'<text x="0" y="{ys + 4}" fill="#aab2c3" font-size="14" font-family="IBM Plex Mono, monospace">{tr("Scheduled", "予定")}</text>'
                     f'<text x="0" y="{yo + 4}" fill="#aab2c3" font-size="14" font-family="IBM Plex Mono, monospace">{tr("Seen", "確認")}</text>')
        # long waits: a gap between trains seen at least twice the longest scheduled gap it overlaps, and 10+ minutes
        for t0, t1 in zip(seen, seen[1:]):
            g = t1 - t0
            if g < 600:
                continue
            i, j = max(1, bisect.bisect_right(sch, t0)), min(len(sch) - 1, bisect.bisect_left(sch, t1))
            sg = max((sch[x] - sch[x - 1] for x in range(i, j + 1)), default=None)
            if sg and g >= 2 * sg:
                x0, x1 = X(t0), X(t1)
                parts.append(f'<rect x="{x0:.1f}" y="{ys - 14}" width="{x1 - x0:.1f}" height="{yo - ys + 28}" fill="#ffd23a" opacity=".16"/>')
                if x1 - x0 > 46:
                    parts.append(f'<text x="{(x0 + x1) / 2:.1f}" y="{ys - 18}" text-anchor="middle" fill="#ffd23a" font-size="12" font-family="IBM Plex Mono, monospace">{gap_min(g)}</text>')
        for idx, t in enumerate(sch):
            c = "#8a93a6" if idx in ran else ("#ffd23a" if _covered(day, t) else "#3a4152")
            parts.append(f'<line x1="{X(t):.1f}" x2="{X(t):.1f}" y1="{ys - 10}" y2="{ys + 10}" stroke="{c}" stroke-width="1.4"/>')
        for t in seen:
            parts.append(f'<line x1="{X(t):.1f}" x2="{X(t):.1f}" y1="{yo - 10}" y2="{yo + 10}" stroke="{color}" stroke-width="1.4"/>')
        for h in range(24):                                     # one hover target per hour
            a = day0 + h * 3600
            n = [idx for idx, t in enumerate(sch) if a <= t < a + 3600]
            if not n:
                continue
            ok = sum(1 for idx in n if idx in ran)
            ns = sum(1 for t in seen if a <= t < a + 3600)
            missed = sum(1 for idx in n if idx not in ran and _covered(day, sch[idx]))
            tip = (f"<b>{clock(di, a, tz)}–{clock(di, a + 3600, tz)}</b> " + html.escape(tr("toward " + s["toward"], s["toward"] + "方面"), quote=False) + "<br>"
                   + tr(f"Scheduled {len(n)} · ran {ok} · seen {ns}", f"予定 {len(n)}本・運行 {ok}本・確認 {ns}本")
                   + (tr(f"<br>Missed {missed}", f"<br>欠落 {missed}本") if missed else ""))
            parts.append(f'<rect x="{X(a):.1f}" y="{top + 14}" width="{X(a + 3600) - X(a):.1f}" height="{block - 18}" fill="transparent" data-tip="{esc(tip)}"/>')
    return (f'<svg class="wholeday" viewBox="0 0 {W} {H}" role="img" aria-label="{tr("The whole day, scheduled and seen", "1日全体の予定と確認")}">'
            f'{"".join(parts)}</svg>')


def station_vs_line(day, lid):
    """'At Pulaski, 96.1% of scheduled trains ran. Across the whole line, 95.4%.' for one day."""
    x = day["lines"].get(lid, {})
    strips = x.get("day_strip") or []
    cov = lambda t: _covered(day, t)
    n = sum(1 for s in strips for t in s["sched"] if cov(t))
    ran = sum(len(s["ran"]) for s in strips)
    if not n or not x.get("del_den"):
        return ""
    st, whole = ran / n, x["del_num"] / x["del_den"]
    name = esc(x.get("ref_name", ""))
    return (f'<p class="muted" style="font-size:13px;margin:8px 0 0">'
            + tr(f"At {name}, {pct(st)} of scheduled trains ran. Across every station on the line, {pct(whole)}.",
                 f"{name}駅の運行率は{pct(st)}、路線の全駅では{pct(whole)}でした。") + "</p>")


CITY_DAY0 = 3 * 3600                                            # every city's day runs 3:00 to 3:00


def _covered(day, t):
    return not any(a <= t < b for a, b in day.get("uncovered", []))


def incident_timeline(inc, date_iso, color, tz, run_word="run"):
    """Every scheduled train and every train seen at the station, an hour or so either side of the gap."""
    lo, hi = inc["from"] - 2400, inc["to"] + 2400
    W, H, l, r = 720, 150, 90, 12
    X = lambda s: l + (W - l - r) * (s - lo) / (hi - lo)
    parts = [f'<rect x="{X(inc["from"]):.1f}" y="18" width="{max(2, X(inc["to"]) - X(inc["from"])):.1f}" height="104" fill="#ffd23a" opacity=".08"/>',
             f'<text x="0" y="52" fill="#aab2c3" font-size="12" font-family="IBM Plex Mono, monospace">{tr("Scheduled", "予定")}</text>',
             f'<text x="0" y="102" fill="#aab2c3" font-size="12" font-family="IBM Plex Mono, monospace">{tr("Seen", "確認")}</text>',
             f'<line x1="{l}" x2="{W - r}" y1="47" y2="47" stroke="#1b1f2b"/><line x1="{l}" x2="{W - r}" y1="97" y2="97" stroke="#1b1f2b"/>']
    for s in inc["sched"]:
        if lo <= s <= hi:
            parts.append(f'<g data-tip="{esc("<b>" + tr("Scheduled", "予定") + "</b><br>" + clock(date_iso, s, tz))}" tabindex="0"><rect x="{X(s) - 6:.1f}" y="32" width="12" height="30" fill="transparent"/><line x1="{X(s):.1f}" x2="{X(s):.1f}" y1="36" y2="58" stroke="#8a93a6" stroke-width="2" stroke-linecap="round"/></g>')
    for s, rn in inc["seen"]:
        if lo <= s <= hi:
            hot = rn in inc["runs"]
            parts.append(f'<g data-tip="{esc(tr(f"<b>{run_word.capitalize()} {rn}</b><br>passed at {clock_s(date_iso, s, tz)}", f"<b>{run_ja(rn)}</b><br>{clock_s(date_iso, s, tz)}に通過"))}" tabindex="0"><rect x="{X(s) - 6:.1f}" y="82" width="12" height="30" fill="transparent"/>'
                         f'<line x1="{X(s):.1f}" x2="{X(s):.1f}" y1="86" y2="108" stroke="{color}" stroke-width="{3 if hot else 2}" stroke-linecap="round"/>'
                         + (f'<text x="{X(s):.1f}" y="124" text-anchor="middle" fill="#e9ecf3" font-size="11" font-family="IBM Plex Mono, monospace">{esc(str(rn)[:10])}</text>' if hot else "") + '</g>')
    step = 900 if hi - lo > 4000 else 600
    s = (lo // step + 1) * step
    while s < hi:
        parts.append(f'<line x1="{X(s):.1f}" x2="{X(s):.1f}" y1="128" y2="132" stroke="#3a4152"/><text x="{X(s):.1f}" y="146" text-anchor="middle" fill="#6e7789" font-size="11" font-family="IBM Plex Mono, monospace">{clock(date_iso, s, tz)}</text>')
        s += step
    gap_mid = (X(inc["from"]) + X(inc["to"])) / 2
    parts.append(f'<text x="{gap_mid:.1f}" y="14" text-anchor="middle" fill="#ffd23a" font-size="12" font-family="IBM Plex Mono, monospace">{tr(gap_min(inc["gap_s"]) + " gap", gap_min(inc["gap_s"]) + "の空白")}</text>')
    return f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{tr("Scheduled and seen trains around the incident", "前後の予定と確認した電車")}">{"".join(parts)}</svg>'



# ---------- neon pieces: city map and line strips (still; glow only) ----------
def _chains(patterns):
    """Turn a line's stop patterns into clean strokes: every track segment once, joined where the line doesn't
    branch, so a trunk shared by two branches is drawn once and each branch gets its own tail."""
    adj = {}
    for pat in patterns:
        for a, b in zip(pat, pat[1:]):
            if a != b:
                adj.setdefault(a, set()).add(b); adj.setdefault(b, set()).add(a)
    used, out = set(), []
    starts = [n for n in adj if len(adj[n]) != 2] or list(adj)[:1]
    for s0 in starts + list(adj):
        for nb in sorted(adj[s0]):
            if frozenset((s0, nb)) in used:
                continue
            path, prev, cur = [s0], s0, nb
            used.add(frozenset((s0, nb)))
            while True:
                path.append(cur)
                nxt = [x for x in adj[cur] if x != prev and frozenset((cur, x)) not in used]
                if len(adj[cur]) != 2 or not nxt:
                    break
                used.add(frozenset((cur, nxt[0]))); prev, cur = cur, nxt[0]
            out.append(path)
    return out


def city_map(city, week, per, pending=False):
    """The city's lines drawn from real station positions, as neon tubes. Hover a line for its grade."""
    day = next((d for d in reversed(week) if d.get("map")), None)
    if not day:
        return ""
    coords, shapes = day["coords"], day["map"]
    pts = [c for c in coords.values()]
    if len(pts) < 2:
        return ""
    import math
    la0, la1 = min(p[0] for p in pts), max(p[0] for p in pts)
    lo0, lo1 = min(p[1] for p in pts), max(p[1] for p in pts)
    k = math.cos(math.radians((la0 + la1) / 2))
    w_geo, h_geo = max(1e-6, (lo1 - lo0) * k), max(1e-6, la1 - la0)
    W = 500.0
    H = min(720.0, max(260.0, W * h_geo / w_geo))
    pad = 18
    sc = min((W - 2 * pad) / w_geo, (H - 2 * pad) / h_geo)
    ox = (W - sc * w_geo) / 2; oy = (H - sc * h_geo) / 2
    X = lambda p: ox + (p[1] - lo0) * k * sc
    Y = lambda p: oy + (la1 - p[0]) * sc
    fid = f"glow-{city.CITY['id']}"
    halo, tube, core, hits, ends = [], [], [], [], []
    for L in city.LINES:
        for sq in _chains(shapes.get(L["id"], [])):
            d = "M" + " L".join(f"{X(coords[st]):.1f},{Y(coords[st]):.1f}" for st in sq)
            m = per.get(L["id"], {})
            gc = GRADE_COLOR["–" if pending or m.get("score") is None else m["grade"]]
            halo.append(f'<path class="t" d="{d}" style="--l:{L["color"]};--g:{gc}"/>')
            tube.append(f'<path class="t" d="{d}" style="--l:{L["color"]};--g:{gc}"/>')
            core.append(f'<path d="{d}"/>')
            if pending:
                tip = esc(f"<b>{line_title(L)}</b><br>" + tr(f"Not graded yet · {pct(m.get('delivered'))} of trains ran", f"評価前・運行率 {pct(m.get('delivered'))}"))
            else:
                tip = esc(f"<b>{line_title(L)}</b><br>" + (tr(f"Grade {m['grade']} · {m['score']:.0f}/100", f"評価 {m['grade']}・{m['score']:.0f}点")
                                                       if m.get("score") is not None else tr("Not graded", "評価対象外")))
            hits.append(f'<path d="{d}" data-tip="{tip}" tabindex="0"/>')
            for st in (sq[0], sq[-1]):
                ends.append(f'<circle class="t" cx="{X(coords[st]):.1f}" cy="{Y(coords[st]):.1f}" r="2.6" fill="#05060a" style="--l:{L["color"]};--g:{gc}" stroke-width="1.4"/>')
    return (f'<figure class="citymap"><svg viewBox="0 0 {W:.0f} {H:.0f}" role="img" aria-label="{tr("Map of the lines", "路線図")}: {esc(city.CITY["system"])}">'
            f'<defs><filter id="{fid}" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="4"/></filter></defs>'
            f'<g fill="none" stroke-linecap="round" stroke-linejoin="round">'
            f'<g filter="url(#{fid})" stroke-width="7" opacity=".55">{"".join(halo)}</g>'
            f'<g stroke-width="2.6">{"".join(tube)}</g>'
            f'<g stroke="#fff" stroke-width=".8" opacity=".55">{"".join(core)}</g>'
            f'<g stroke="transparent" stroke-width="12" class="hit">{"".join(hits)}</g></g>'
            f'{"".join(dict.fromkeys(ends))}</svg>'
            + ("" if pending else
               '<div class="mapbar"><button type="button" class="mapmode" aria-pressed="false">' + tr("Color by grade", "評価で色分け") + '</button>'
               '<span class="mapkey" aria-hidden="true">' + "".join(f'<i style="--g:{GRADE_COLOR[g]}">{g}</i>' for g in "ABCDF") + '</span></div>')
            + '<figcaption>' + tr(f'Lines drawn from station positions in the timetable. Hover or tap a line for its {"numbers" if pending else "grade"}.',
                                  f'路線は時刻表データの駅位置から描いています。路線にカーソルを合わせるかタップすると{"数値" if pending else "評価"}が出ます。')
            + '</figcaption></figure>')


def line_strip(week, lid, color, tz):
    """A neon tube for the line's latest day: one lit segment per hour, brighter the more of its trains ran."""
    day = next((d for d in reversed(week) if d["lines"].get(lid, {}).get("by_hour")), None)
    if not day:
        return ""
    bh = {int(h): v for h, v in day["lines"][lid]["by_hour"].items()}
    W, n = 240, 24
    seg = (W - 8) / n
    lit, worst = [], None
    for i, h in enumerate(range(3, 27)):
        s_, r_ = bh.get(h, [0, 0])
        if not s_:
            continue
        x = r_ / s_
        if worst is None or x < worst[1]:
            worst = (h, x)
        lit.append(f'<rect x="{4 + i * seg + .7:.1f}" y="4.5" width="{seg - 1.4:.1f}" height="5" rx="1.5" fill="{color}" opacity="{.1 + .9 * min(1.0, max(0.0, (x - .7) / .3)) ** 1.6:.2f}"/>')
    s_tot = sum(v[0] for v in bh.values()); r_tot = sum(v[1] for v in bh.values())
    tip = f"<b>{day_label(day['date'])}</b><br>" + tr(f"{pct(r_tot / s_tot if s_tot else None)} of trains ran, hour by hour",
                                                     f"運行率 {pct(r_tot / s_tot if s_tot else None)}（1時間ごと）")
    if worst:
        tip += tr(f"<br>Weakest hour: {clock(day['date'], worst[0] * 3600, tz)} ({pct(worst[1])})",
                  f"<br>最も運行率が低い時間帯：{worst[0] % 24}時台（{pct(worst[1])}）")
    fid = f"strip-{lid}"
    # the service day runs 3:00 to 3:00, so the marks sit at its quarters, with the ends lined up with the tube's ends
    q = [(4 + k * 6 * seg, f"{(3 + k * 6) % 24}:00", ("start", "middle", "middle", "middle", "end")[k]) for k in range(5)]
    marks = "".join(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="14" y2="17" stroke="#3a4152"/>'
                    f'<text x="{x:.1f}" y="26" text-anchor="{a}">{lab}</text>' for x, lab, a in q)
    head = f'<text x="{W / 2:.0f}" y="8" text-anchor="middle">{day["date"][5:].replace("-", ".")} {tr("by hour", "時間別")}</text>'
    return (f'<svg class="strip" viewBox="0 0 {W} 41" data-tip="{esc(tip)}" role="img" aria-label="{tr("Trains that ran each hour", "1時間ごとの運行")}: {esc(day_label(day["date"]))}">'
            f'<defs><filter id="{fid}" x="-5%" y="-80%" width="110%" height="260%"><feGaussianBlur stdDeviation="1.6"/></filter></defs>'
            f'<g class="marks">{head}</g><g transform="translate(0 12)">'
            f'<rect x=".5" y="1.5" width="{W - 1}" height="11" rx="5.5" fill="rgba(255,255,255,.015)" stroke="{color}" stroke-opacity=".28"/>'
            f'<g filter="url(#{fid})">{"".join(lit)}</g><g>{"".join(lit)}</g><g class="marks">{marks}</g></g></svg>')


# ---------- pages ----------
SOON = [("North America", [("New York", "Subway"), ("Washington DC", "Metrorail"), ("San Francisco", "BART"), ("Boston", "MBTA subway"),
                          ("Atlanta", "MARTA rail"), ("Minneapolis", "METRO light rail")]),
        ("South America", [("Buenos Aires", "Subte")]),
        ("Europe", [("London", "Underground"), ("Prague", "Metro")]),
        ("Asia", [("Tokyo", "Tokyo Metro + Toei")]),
        ("Australia", [("Sydney", "Sydney Trains + Metro")])]


def stamp(tz, label):
    now = datetime.datetime.now(tz)
    return tr(f"{now:%b} {now.day}, {now:%Y}, {now:%H:%M} {label} time", f"{now.year}年{now.month}月{now.day}日 {now:%H:%M}（{label}時間）")


def line_title(L):
    """A line's name: on the Japanese site, Tokyo's lines use their Japanese names."""
    return L["local"] if i18n.ja() and L.get("local") else L["title"]


def run_ja(rn):
    """'803号' for a run number, '列車 1234' for a longer train id."""
    rn = str(rn)
    return f"{rn}号" if rn.isdigit() and len(rn) <= 4 else f"列車 {rn}"


def train_of(L, plural=False):
    """'A train', 'Red Line train', '42 St Shuttle train'."""
    t = L["title"] if L["title"].endswith(" train") else L["title"] + " train"
    return t + ("s" if plural else "")


def title_html(L):
    """The line's name in its color, the rest of the title plain: 'Red' Line, 'A' train, '42 St Shuttle'."""
    if i18n.ja() and L.get("local"):
        return f'<span style="color:{L["color"]}">{esc(L["local"])}</span>'
    t, n = L["title"], L["name"]
    if t.startswith(n + " "):
        return f'<span style="color:{L["color"]}">{esc(n)}</span>{esc(t[len(n):])}'
    return f'<span style="color:{L["color"]}">{esc(t)}</span>'


def long_cls(L):
    return ' class="long"' if max(len(w) for w in L["title"].split()) >= 9 else ""


def local_tag(L):
    if i18n.ja():
        return ""                       # the Japanese name is already the title
    return f' · <span lang="ja">{esc(L["local"])}</span>' if L.get("local") else ""


def kind_label(kind):
    return tr("Long wait", "長い待ち") if kind == "gap" else tr("Bunched", "間隔の詰まり")


def apart(s):
    return tr("same minute", "同じ1分以内") if s < 60 else tr(f"{gap_min(s)} apart", f"{gap_min(s)}差")


def toward(i):
    return tr(f"{esc(i['station_name'])} toward {esc(i['toward'])}", f"{esc(i['station_name'])}（{esc(i['toward'])}方面）")


def score_label(sc):
    return tr(f"{sc:.0f}/100", f"{sc:.0f}点")


def gap_tag(m):
    return f'{tr(" · ", "・")}{every(m["gap"])}' if m.get("gap") else ""


def not_graded_why(m):
    """Why a line has no grade, as a sentence."""
    if m["trips"] == 0:
        return tr("No trains scheduled this week.", "今週は運行予定がありません。")
    if m["sched_events"] == 0:
        return tr("Every stop is a terminal, so there is nothing in between to time.", "全駅が終点のため、途中で計測できる駅がありません。")
    return tr("Not enough data this week.", "今週はデータが足りません。")


def source_line(C, rel):
    """Where every number on a city or line page comes from, and where to report an error."""
    who = C.get("agency_possessive") or f"{C['agency_short']}'s"
    return ('<p class="source">' + tr(f"Every number on this page comes from {esc(who)} own published timetables and live train data. ",
                                       f"このページの数字はすべて、{esc(field(C, 'agency_short'))}自身が公表している時刻表とリアルタイムの列車データから算出しています。")
            + f'<a href="{rel}corrections.html">{tr("Spot an error?", "誤りを見つけたら")}</a></p>')


def not_today():
    return f'<p class="muted">{tr("Not scheduled this day.", "この日は運行予定がありません。")}</p>'


def ask_section(city, week, per, cscore, cgrade, pending, ctx):
    """The 'Ask for better service' box on a city page. Its options are kept for the full page too."""
    C = city.CITY
    cid = C["id"]
    if not speakup.has(cid) or not week or cid not in ctx.get("city_comp", {}):
        return ""
    lang = speakup.msg_lang(cid)
    base = ctx.get("base") or speakup.DEFAULT_BASE
    root = f"{base}/ja" if lang == "ja" else base
    span = speakup.span_text(week, lang)
    facts = next(f for f in ctx["speak"] if f["cid"] == cid)
    whole = speakup.line_facts({"delivered": facts["delivered"], "grade": cgrade, "score": cscore}, ctx["city_comp"][cid])
    opts = [("all", tr("Every line", "全路線"), speakup.message(city, None, whole, span, ctx["speak"], f"{root}/{C['slug']}/", lang, pending,
                                                                 speakup.seed_of(cid, "all", week[-1]["date"])))]
    for L in city.LINES:
        m = per[L["id"]]
        if not m["sched_events"]:
            continue
        f = speakup.line_facts(m, report.computed(city, week, L["id"]))
        label = (L.get("local") or L["title"]) if lang == "ja" else L["title"]
        opts.append((L["id"], line_title(L), speakup.message(city, label, f, span, ctx["speak"], f"{root}/{C['slug']}/{L['id']}/", lang,
                                                              pending or m["score"] is None, speakup.seed_of(cid, L["id"], week[-1]["date"]))))
    ctx["ask"][cid] = opts
    ctx.setdefault("ask_whole", {})[cid] = whole
    return (f'<section id="ask"><h2>{tr("Ask for better service", "改善を求める")}</h2><p class="lede">{speakup.lede(city)}</p>'
            f'{speakup.box(city, opts, "../", f"../better-service.html#{cid}", pending)}</section>')


def build_city(city, days, root, out, ctx):
    """Every page for one city. Returns its row for the league table, or None if it has no full week yet."""
    C, LINES = city.CITY, city.LINES
    BY_ID = {L["id"]: L for L in LINES}
    cid, slug, tz = C["id"], C["slug"], ZoneInfo(C["tz"])
    cname = city_name(C)
    upd = stamp(tz, cname)
    dre = ctx.get("data_rel", "")          # the Japanese pages share the English site's data files
    cities = (city,)
    week = days[-WINDOW:]
    prev = days[-2 * WINDOW:-WINDOW] if len(days) >= 2 * WINDOW else []
    per = {L["id"]: measures(week, L["id"]) for L in LINES}
    per_prev = {L["id"]: measures(prev, L["id"]) for L in LINES} if prev else {}
    n_full = sum(1 for d in days if d.get("completeness", 0) >= FULL_DAY)
    pending = n_full < FIRST_GRADE_DAYS
    # the first grade is published the morning after the 7th full day; assumes every day from here on is full
    due_date = datetime.date.fromisoformat(days[-1]["date"]) + datetime.timedelta(days=FIRST_GRADE_DAYS - n_full + 1)
    due = day_label(due_date.isoformat())
    cscore = None if pending else city_grade(per)
    cgap = city_gap(per)
    cgrade = grade(cscore)
    span = day_label(week[0]['date']) if len(week) == 1 else f"{day_label(week[0]['date'])}{tr(' – ', '〜')}{day_label(week[-1]['date'])}"
    incidents = [i for d in week for i in d["incidents"]]
    eyebrow = f"{place(C['system'])}{tr(' · ', '・')}{span}"
    os.makedirs(os.path.join(out, slug, "incident"), exist_ok=True)
    if not dre:
        os.makedirs(os.path.join(out, "data", slug, "evidence"), exist_ok=True)
    ck = lambda di, s: clock(di, s, tz)
    cks = lambda di, s: clock_s(di, s, tz)
    rw = C["run_word"]

    # ---- superlatives ----
    # the trip threshold scales with the days collected, so a city's first days aren't left to a single busy line
    min_trips = max(20, round(MIN_TRIPS * len(week) / WINDOW))
    elig = {k: m for k, m in per.items() if m["trips"] >= min_trips and m["score"] is not None}
    awards = []

    def add(what, lid, val, why, href):
        awards.append((what, lid, val, why, href))
    if elig:
        best = max(elig, key=lambda k: elig[k]["delivered"] or 0); worst = min(elig, key=lambda k: elig[k]["delivered"] or 1)
        if len(elig) >= 2:
            b = elig[best]
            add(tr("Most reliable", "運行率 最高"), best, pct(b["delivered"]),
                tr(f"of scheduled trains ran ({fmt_n(b['seen_events'])} of {fmt_n(b['sched_events'])} station stops)",
                   f"予定どおり運行（停車{fmt_n(b['sched_events'])}回中{fmt_n(b['seen_events'])}回）"), f"{best}/index.html")
        if len(elig) >= 2 and worst != best:
            wm = elig[worst]; miss = fmt_n(wm['sched_events'] - wm['seen_events'])
            add(tr("Least reliable", "運行率 最低"), worst, pct(wm["delivered"]),
                tr(f"of scheduled trains ran ({miss} station stops missing)", f"予定どおり運行（停車{miss}回が欠落）"), f"{worst}/index.html")
        be = {k: m for k, m in elig.items() if m["bunching"] is not None}
        if len(be) >= 2:                    # a best and a worst need at least two lines to compare
            lb = min(be, key=lambda k: be[k]["bunching"]); mb = max(be, key=lambda k: be[k]["bunching"])
            add(tr("Least bunching", "間隔の詰まり 最少"), lb, pct(be[lb]["bunching"]),
                tr("of gaps between trains were bunched", "運転間隔が詰まっていた割合"), f"{lb}/index.html")
            if be[mb]["bunching"] > 0 and mb != lb:
                add(tr("Most bunching", "間隔の詰まり 最多"), mb, pct(be[mb]["bunching"]),
                    tr(f"of gaps were bunched ({fmt_n(be[mb]['bunch_n'])} times trains ran in pairs)",
                       f"運転間隔が詰まっていた割合（2本続けて来たのは{fmt_n(be[mb]['bunch_n'])}回）"), f"{mb}/index.html")
        gaps = [i for i in incidents if i["kind"] == "gap" and i["line"] in elig]
        if gaps:
            g = max(gaps, key=lambda i: i["gap_s"] - i["sched_gap_s"])
            add(tr("Longest wait", "最長の待ち時間"), g["line"],
                tr(f"{gap_min(g['gap_s'])} at {g['station_name']}", f"{g['station_name']}で{gap_min(g['gap_s'])}"),
                tr(f"scheduled every {gap_min(g['sched_gap_s'])} · {day_label(g['id'][:10])}, {ck(g['id'][:10], g['to'])}",
                   f"予定は{gap_min(g['sched_gap_s'])}ごと・{day_label(g['id'][:10])} {ck(g['id'][:10], g['to'])}"), f"incident/{g['id']}.html")
        dl = max(elig, key=lambda k: elig[k]["delays"] or 0)
        if elig[dl]["delays"]:
            dm_ = elig[dl]
            add(tr("Most delays", "遅延 最多"), dl, pct(dm_["delays"]),
                tr(f"{C['delay_what']} ({fmt_n(dm_['runs_delayed'])} of {fmt_n(dm_['delay_runs'])})",
                   f"{field(C, 'delay_what')}（{fmt_n(dm_['delay_runs'])}本中{fmt_n(dm_['runs_delayed'])}本）"), f"{dl}/index.html")
        al = max(elig, key=lambda k: elig[k]["alerts"])
        if elig[al]["alerts"]:
            na = elig[al]['alerts']
            add(tr("Most service alerts", "運行情報 最多"), al, tr(f"{na} alert{'s' if na != 1 else ''}", f"{na}件"),
                tr(f"significant unplanned disruptions posted by {C['agency_short']}", f"{field(C, 'agency_short')}が出した計画外の重大な運行障害"), f"{al}/index.html")
        if per_prev:
            imp = {k: m["score"] - per_prev[k]["score"] for k, m in elig.items() if per_prev.get(k, {}).get("score") is not None}
            if imp:
                mi = max(imp, key=imp.get)
                if imp[mi] >= 1:                    # under a point is noise, not improvement
                    add(tr("Most improved", "最も改善"), mi, tr(f"+{imp[mi]:.1f} points", f"+{imp[mi]:.1f}点"),
                        tr(f"score {per_prev[mi]['score']:.0f} → {per[mi]['score']:.0f} versus the week before",
                           f"前週比 {per_prev[mi]['score']:.0f}→{per[mi]['score']:.0f}点"), f"{mi}/index.html")

    def award_html(a):
        what, lid, val, why, href = a
        L = BY_ID[lid]
        return (f'<a class="award" href="{href}" style="--c:{L["color"]}"><span class="what">{esc(what)}</span>'
                f'<span class="who"><i class="swatch" aria-hidden="true"></i>{esc(line_title(L))}</span>'
                f'<span class="val">{esc(val)}</span><span class="why">{esc(why)}</span><span class="go">{tr("See the receipts →", "記録を見る →")}</span></a>')

    # ---- city overview ----
    cards = []
    for L in LINES:
        m = per[L["id"]]
        if m["score"] is None:
            cards.append(f'<a class="lcard" href="{L["id"]}/index.html" style="--c:{L["color"]}">'
                         f'<span class="name"><b{long_cls(L)}>{esc(line_title(L))}</b><span>{tr("not graded", "評価対象外")}{local_tag(L)}</span></span>'
                         f'<span class="grade ng" style="--g:{GRADE_COLOR["–"]}">–</span>'
                         f'<span class="why">{esc(not_graded_why(m))}</span></a>')
            continue
        if pending:
            cards.append(f'<a class="lcard" href="{L["id"]}/index.html" style="--c:{L["color"]}">'
                         f'<span class="name"><b{long_cls(L)}>{esc(line_title(L))}</b><span>{tr("not graded yet", "評価前")}{gap_tag(m)}{local_tag(L)}</span></span>'
                         f'<span class="grade ng" style="--g:{GRADE_COLOR["–"]}">–</span>'
                         f'{line_strip(week, L["id"], L["color"], tz)}{week_blocks(week, L["id"], True)}'
                         f'<dl><div><dt>{tr("Ran", "運行率")}</dt><dd>{pct(m["delivered"])}</dd></div><div><dt>{tr("Extra wait", "待ち時間")}</dt><dd>{mins(m["excess_wait"])}</dd></div>'
                         f'<div><dt>{tr("Bunched", "間隔の詰まり")}</dt><dd>{pct(m["bunching"]) if m["bunching"] is not None else tr("n/a", "―")}</dd></div></dl></a>')
            continue
        bdl = breakdown({L["id"]: m}) or {}
        cards.append(f'<a class="lcard" href="{L["id"]}/index.html" style="--c:{L["color"]}">'
                     f'<span class="name"><b{long_cls(L)}>{esc(line_title(L))}</b><span>{score_label(m["score"])}{gap_tag(m)}{local_tag(L)}</span></span>'
                     f'<span class="grade" style="--g:{GRADE_COLOR[m["grade"]]}">{m["grade"]}</span>'
                     f'{line_strip(week, L["id"], L["color"], tz)}{week_blocks(week, L["id"])}'
                     f'<dl><div><dt>{tr("Ran", "運行率")}</dt><dd>{pct(m["delivered"])}{pts_tag(bdl.get("delivered"))}</dd></div>'
                     f'<div><dt>{tr("Extra wait", "待ち時間")}</dt><dd>{mins(m["excess_wait"])}{pts_tag(bdl.get("wait"))}</dd></div>'
                     f'<div><dt>{tr("Bunched", "間隔の詰まり")}</dt><dd>{pct(m["bunching"]) if m["bunching"] is not None else tr("n/a", "―")}{pts_tag(bdl.get("bunching"), tr("not graded", "対象外"))}</dd></div>'
                     f'<div><dt>{tr("Long waits", "長い待ち")}</dt><dd>{lw_rate(m.get("longwait"))}{pts_tag(bdl.get("longwait"))}</dd></div></dl></a>')
    tot_s = sum(m["sched_events"] for m in per.values()); tot_seen = sum(m["seen_events"] for m in per.values())
    comp = sum(d["completeness"] for d in week) / len(week)
    sum_day = lambda d, k: sum(L[k] for L in d["lines"].values())
    day_rows = "".join(
        f"<tr><td>{day_label(d['date'])}</td><td>{pct(d['completeness'])}</td><td>{fmt_n(sum_day(d, 'del_den'))}</td><td>{fmt_n(sum_day(d, 'del_num'))}</td>"
        f"<td>{pct(sum_day(d, 'del_num') / max(1, sum_day(d, 'del_den')))}</td>"
        f"<td><a href='../{dre}data/{slug}/{d['date']}.csv'>CSV</a> · <a href='../{dre}data/{slug}/{d['date']}.json'>JSON</a></td></tr>" for d in reversed(week))
    cmap = city_map(city, week, per, pending)
    w_ = {k: int(v * 100) for k, v in WEIGHTS.items()}
    points_note = ("" if pending else tr(f" Under each measure are the points it earned out of 100: trains that ran count for {w_['delivered']}% of the score, "
                                         f"extra wait {w_['wait']}%, bunching {w_['bunching']}%, and long waits {w_['longwait']}%.",
                                         f"各指標の下は100点満点での得点です。配分は運行した電車{w_['delivered']}%、余分な待ち時間{w_['wait']}%、間隔の詰まり{w_['bunching']}%、長い待ち{w_['longwait']}%。"))
    if len(week) >= WINDOW:
        trips_when = tr("in the week", "週に")
    elif len(week) == 1:
        trips_when = tr("on this one day", "この1日で")
    else:
        trips_when = tr(f"over these {len(week)} days", f"この{len(week)}日間で")
    this_week = tr(f"The best and worst lines this week. A line needs at least {min_trips} scheduled trips {trips_when} to appear here.",
                   f"今週、最も良かった路線と悪かった路線。{trips_when}{min_trips}本以上の運行予定がある路線が対象です。")
    lines_lede = tr("The blocks are the last seven days, one per day, in that day's grade, with the date (month.day) under each. The glowing tube is "
                    "the latest day, hour by hour: a segment shines brighter the more of that hour's trains ran, and fades as trains go missing. "
                    "A striped base on a block means the agency posted planned work on the line that day. "
                    "Next to each score is how often the line is scheduled." + points_note,
                    "ブロックは直近7日間の日ごとの評価で、下に日付（月.日）を表示しています。光る管は最新の1日を1時間ごとに示したもので、"
                    "その時間の電車が多く走るほど明るく、欠けるほど暗くなります。ブロックの下部が縞模様の日は、事業者がその路線で計画工事を告知した日です。"
                    "スコアの横は、その路線のダイヤ上の運転間隔です。" + points_note)
    ask_html = ask_section(city, week, per, cscore, cgrade, pending, ctx)
    stops_line = tr(f"{fmt_n(tot_seen)} of {fmt_n(tot_s)} scheduled station stops over {len(week)} day{'s' if len(week) != 1 else ''}. ",
                    f"{len(week)}日間で、予定された停車{fmt_n(tot_s)}回のうち{fmt_n(tot_seen)}回を確認。")
    ch = f"""
<p class="eyebrow">{esc(eyebrow)}</p>
<h1>{esc(cname)}</h1>
<div class="hero{' with-map' if cmap else ''}" style="--g:{GRADE_COLOR[cgrade]}"><span class="grade{' ng' if pending else ''}" style="--g:{GRADE_COLOR[cgrade]}" aria-label="{tr('Not graded yet', '評価前') if pending else tr('Grade ', '評価 ') + cgrade}">{'?' if pending else cgrade}</span>
<div class="facts">{pending_facts(*city_parts(per), n_full, due, "../", cgap, due_date=due_date) if pending else hero_facts(cscore, *city_parts(per), "../", breakdown(per), cgap, longwait=city_longwait(per))}
{waits_html(city_waits(per), tz, {L["id"]: L for L in LINES})}<span class="muted">{stops_line}{coverage_note(comp)}</span></div>{cmap}</div>
{source_line(C, "../")}{f'<p class="source">{esc(field(C, "ungraded_note"))}</p>' if C.get("ungraded_note") else ""}
<section><h2>{tr("This week", "今週")}</h2><p class="lede">{this_week}</p>
<div class="awards">{''.join(award_html(a) for a in awards)}</div></section>
{history_html(days, [L["id"] for L in LINES], GRADE_COLOR[cgrade], pending)}
<p class="lede rc-link"><a href="../report-card.html">{tr(f"See how {esc(cname)} compares on the report card →", f"成績表で{esc(cname)}を他都市と比べる →")}</a></p>
<section{' class="many-lines"' if len(LINES) > 10 else ''}><h2>{tr("Every line", "全路線")}</h2><p class="lede">{lines_lede}</p><div class="lines{' many' if len(LINES) > 10 else ''}">{''.join(cards)}</div></section>
{ask_html}<section><h2>{tr("Daily data", "日別データ")}</h2><p class="lede">{tr("Download any day. Each file has the counts every grade is built from.", "日ごとにダウンロードできます。各ファイルに、評価の元になった集計がすべて入っています。")}</p>
<div class="tbl"><table><thead><tr>{"".join(f"<th>{h}</th>" for h in (tr("Day", "日付"), tr("Coverage", "記録率"), tr("Scheduled stops", "予定停車数"), tr("Seen", "確認数"), tr("Ran", "運行率"), tr("Files", "ファイル")))}</tr></thead><tbody>{day_rows}</tbody></table></div></section>"""
    open(os.path.join(out, slug, "index.html"), "w", encoding="utf-8").write(page(f"{cname} · Timetable Test", ch, "../", ctx, [(cname, None)],
                                                               tr(f"{C['system']} graded against its own schedule.", f"{place(C['system'])}を、自ら公表した時刻表と比べて評価。"),
                                                               cities, upd, path=f"{slug}/index.html"))

    # ---- which incidents get a page: each line's worst six waits and four closest bunches ----
    def top_incidents(lid):
        mine = [i for i in incidents if i["line"] == lid]
        return (sorted([i for i in mine if i["kind"] == "gap"], key=lambda i: -(i["gap_s"] - i["sched_gap_s"]))[:6] +
                sorted([i for i in mine if i["kind"] == "bunch"], key=lambda i: (i["gap_s"] / i["sched_gap_s"], -i["sched_gap_s"]))[:4])
    linked = {L["id"]: top_incidents(L["id"]) for L in LINES}
    if awards:
        for a in awards:
            if a[4].startswith("incident/"):
                g = next(i for i in incidents if a[4] == f"incident/{i['id']}.html")
                if g not in linked[g["line"]]:
                    linked[g["line"]].append(g)

    # ---- line pages ----
    crumb_city = (cname, f"{slug}/index.html")
    for L in LINES:
        lid, m = L["id"], per[L["id"]]
        os.makedirs(os.path.join(out, slug, lid), exist_ok=True)
        p = m["points"]
        rows = [(tr("Trains ran", "運行した電車"), pct(m["delivered"]),
                 tr(f"{fmt_n(m['seen_events'])} of {fmt_n(m['sched_events'])} scheduled station stops", f"予定停車{fmt_n(m['sched_events'])}回中{fmt_n(m['seen_events'])}回"),
                 p["delivered"], WEIGHTS["delivered"]),
                (tr("Extra wait", "余分な待ち時間"), mins(m["excess_wait"]), tr("average extra wait versus the schedule", "ダイヤと比べた平均の余分な待ち時間"),
                 p["wait"], WEIGHTS["wait"]),
                (tr("Bunching", "間隔の詰まり"), pct(m["bunching"]) if m["bunching"] is not None else tr("n/a", "―"),
                 (tr(f"{fmt_n(m['bunch_n'])} of {fmt_n(m['bunch_den'])} gaps under a quarter of the scheduled gap",
                     f"{fmt_n(m['bunch_den'])}回の間隔のうち{fmt_n(m['bunch_n'])}回が、予定間隔の4分の1未満") if m["bunching"] is not None
                  else tr("fewer than 3 trains out at once, so not graded", "同時に走る列車が3本未満のため対象外")), p["bunching"], WEIGHTS["bunching"]),
                (tr("Long waits", "長い待ち"), lw_rate(m.get("longwait")),
                 (tr(f"{fmt_n(m['unpromised'])} waits over 15 min that the timetable didn't promise, at the busiest station. Shown per day in each direction",
                     f"最も列車の多い駅で、ダイヤにない15分超の待ちが計{fmt_n(m['unpromised'])}回。1日・片方向あたりで表示") if m.get("longwait") is not None
                  else tr("not measured on these days", "この期間は未計測")), p.get("longwait"), WEIGHTS["longwait"])]
        wd, ww, wb, wl = WEIGHTS['delivered'], WEIGHTS['wait'], WEIGHTS['bunching'], WEIGHTS['longwait']
        wnote = tr(f"Each measure is first scored 0 to 100 on its own, then counts for its share of the grade: trains that ran up to {wd * 100:.0f} points, extra wait up to {ww * 100:.0f}, bunching up to {wb * 100:.0f}, long waits up to {wl * 100:.0f}. A measure that isn't graded for a line shares its points among the others. The last column always adds up to the score.", f"各指標はまず単独で0〜100点で採点し、評価への配分に応じて加算します。運行した電車は最大{wd * 100:.0f}点、余分な待ち時間は{ww * 100:.0f}点、間隔の詰まりは{wb * 100:.0f}点、長い待ちは{wl * 100:.0f}点。評価しない指標がある路線では、その配分を残りの指標に振り分けます。右端の列の合計が得点になります。")
        bdl = breakdown({lid: m}) or {}
        def adds(k):
            part = bdl.get(k)
            return "–" if not part or part[0] < .05 else f"{part[1]:.1f} / {part[0]:.0f}"
        keys = ("delivered", "wait", "bunching", "longwait")
        comp_rows = "".join(f"<tr><td>{a}</td><td>{b}</td><td style='text-align:left;white-space:normal'>{c}</td><td>{'–' if pt is None else f'{pt:.0f}'}</td><td>{adds(k)}</td></tr>"
                            for k, (a, b, c, pt, wt) in zip(keys, rows))
        if m["score"] is not None:
            comp_rows += (f"<tr><td><b>{tr('Score', '得点')}</b></td><td></td><td style='text-align:left;white-space:normal'>"
                          f"{tr('added together', '合計')}</td><td></td><td><b>{m['score']:.1f} / 100</b></td></tr>")
        drows = []
        for d in reversed(week):
            dm = measures([d], lid)
            if pending:
                dm = dict(dm, grade="–", score=None)
            wtag = f"<span class='work-tag'>{tr('planned work', '計画工事')}</span>" if work_on(d, lid) else ""
            # a direction the agency's feed went silent on is left out of that day, and says so
            for to in d["lines"].get(lid, {}).get("no_data_dirs") or []:
                wtag += (f"<span class='work-tag' title=\"{esc(tr(f'The live data showed almost no trains toward {to} while the other direction ran normally, so that direction is not counted this day.', f'{to}方面はリアルタイムデータにほとんど列車が表示されず、反対方向は通常どおりだったため、この日のこの方向は数えていません。'))}\">"
                         f"{esc(tr(f'no data toward {to}', f'{to}方面はデータなし'))}</span>")
            drows.append(f"<tr><td>{day_label(d['date'])}{wtag}</td><td><span class='grade' style='--g:{GRADE_COLOR[dm['grade']]}'>{dm['grade']}</span></td><td>{'–' if dm['score'] is None else round(dm['score'])}</td>"
                         f"<td>{pct(dm['delivered'])}</td><td>{mins(dm['excess_wait'])}</td><td>{pct(dm['bunching']) if dm['bunching'] is not None else tr('n/a', '―')}</td>"
                         f"<td>{pct(dm['delays'])}</td><td>{dm['alerts']}</td><td>{pct(d['completeness'])}</td></tr>")
        ref = next((d["lines"][lid].get("ref_name") for d in reversed(week) if d["lines"].get(lid, {}).get("ref_name")), None)
        if ref:
            wtabs = "".join(f'<button type="button" aria-pressed="{str(i == len(week) - 1).lower()}">{day_label(d["date"], short=True)}</button>' for i, d in enumerate(week))
            wpanes = "".join(f'<div data-pane="wholeday" {"" if i == len(week) - 1 else "hidden"}><p class="eyebrow" style="margin:0 0 8px">{day_label(d["date"])}{tr(" · at ", "・")}{esc(d["lines"].get(lid, {}).get("ref_name") or ref)}</p>'
                             f'{whole_day(d, lid, L["color"], tz) if lid in d["lines"] else not_today()}{station_vs_line(d, lid)}</div>' for i, d in enumerate(week))
            whole_lede = tr("Every train the timetable promised at one station, and every train that actually came, from 3:00 to 3:00. "
                            "Yellow ticks are scheduled trains that never came. Shaded stretches are long waits. Hatched stretches are time we weren't recording.",
                            "1つの駅で時刻表が約束したすべての列車と、実際に来たすべての列車（3時〜翌3時）。"
                            "黄色の線は来なかった予定の列車、色付きの部分は長い待ち、斜線は記録できていなかった時間です。")
            why_station = tr("<b>Why this station?</b> It's picked automatically, never by hand: the station with the most scheduled trains. "
                             "On lines where many stations tie, because every train stops everywhere, it's the one nearest the middle of the line. "
                             "The grade itself counts every scheduled train at every station on the line. This chart shows one station so a whole "
                             "day can be read at a glance. Under each day, its share of trains that ran is shown next to the whole line's, so you "
                             "can see how typical it was.",
                             "<b>なぜこの駅か。</b>駅は手作業ではなく自動で選んでいます。予定本数が最も多い駅で、全列車が各駅に停まるなどで多くの駅が並ぶ路線では、"
                             "路線の中央に最も近い駅を選びます。評価そのものは、路線の全駅のすべての予定列車で計算しています。このグラフは1日を一目で見られるよう1駅だけを示したもので、"
                             "各日の下に、この駅の運行率と路線全体の運行率を並べて示しています。")
            whole_html = (f'<section><h2>{tr("The whole day", "1日の全体")}</h2><p class="lede">{whole_lede}</p><p class="source">{why_station}</p>'
                          f'<div class="tabs" data-tabs="wholeday" aria-label="{tr("Day", "日付")}">{wtabs}</div>'
                          f'<div class="chart wide"><div class="legend"><span><i style="background:#8a93a6"></i>{tr("Scheduled, ran", "予定（運行）")}</span>'
                          f'<span><i style="background:#ffd23a"></i>{tr("Scheduled, never came", "予定（欠落）")}</span><span><i style="background:{L["color"]}"></i>{tr("Seen", "確認")}</span>'
                          f'<span><i style="background:rgba(255,210,58,.3)"></i>{tr("Long wait", "長い待ち")}</span><span><i style="background:repeating-linear-gradient(45deg,#3a4152 0 2px,transparent 2px 5px)"></i>{tr("Not recording", "記録なし")}</span></div>{wpanes}</div></section>')
            tabs = "".join(f'<button type="button" aria-pressed="{str(i == len(week) - 1).lower()}">{day_label(d["date"], short=True)}</button>' for i, d in enumerate(week))
            panes = "".join(f'<div data-pane="hours" {"" if i == len(week) - 1 else "hidden"}><p class="eyebrow" style="margin:0 0 8px">{day_label(d["date"])}{tr(" · at ", "・")}{esc(d["lines"].get(lid, {}).get("ref_name") or ref)}</p>{hour_chart(d, lid, L["color"], tz) if lid in d["lines"] else not_today()}</div>' for i, d in enumerate(week))
            hours_lede = tr(f"Scheduled trains against trains seen at {esc(ref)}, the line\u2019s busiest station, both directions.",
                            f"この路線で最も本数の多い{esc(ref)}駅での、予定本数と確認本数（上下線合計）。")
            hours_html = (f'<section><h2>{tr("Trains per hour", "時間ごとの本数")}</h2><p class="lede">{hours_lede}</p>'
                          f'<div class="tabs" data-tabs="hours" aria-label="{tr("Day", "日付")}">{tabs}</div>'
                          f'<div class="chart"><div class="legend"><span><i style="border:1.5px dashed #5a6274"></i>{tr("Scheduled", "予定")}</span><span><i style="background:{L["color"]}"></i>{tr("Seen", "確認")}</span></div>{panes}</div></section>')
        else:
            hours_html = whole_html = ""
        inc_html = "".join(
            f'<a class="inc" href="../incident/{i["id"]}.html"><span class="k {i["kind"]}">{kind_label(i["kind"])}</span>'
            f'<span class="t"><b>{toward(i)}</b><span>{day_label(i["id"][:10])}{tr(", ", " ")}{ck(i["id"][:10], i["to"])}{tr(" · scheduled every ", "・予定は")}{gap_min(i["sched_gap_s"])}{tr("", "ごと")}</span></span>'
            f'<span class="v">{gap_min(i["gap_s"]) if i["kind"] == "gap" else apart(i["gap_s"])}{over_tag(i)}</span></a>' for i in top_incidents(lid)) or f'<p class="muted">{tr("Nothing stood out this week.", "今週は目立った乱れはありません。")}</p>'
        al = [(d["date"], a) for d in week for a in d["lines"].get(lid, {}).get("alerts", [])]
        al_html = "".join(f"<tr><td>{day_label(dd)}{tr(', ', ' ')}{ck(dd, a['seen'])}</td><td style='text-align:left;white-space:normal'>{esc(tidy_text(a.get('headline_ja') if i18n.ja() and a.get('headline_ja') else a['headline']))}</td><td style='text-align:left'>{esc(a.get('impact_ja') if i18n.ja() and a.get('impact_ja') else report.impact(a['impact']))}</td></tr>" for dd, a in al)
        rc_html = ("" if m["score"] is None else
                   f'<section><h2>{tr("Report card", "成績表")}</h2><p class="lede">'
                   + tr(f'When and where this line fell short this week, and what {esc(C["agency_short"])} said about it. <a href="../../report-card.html">Compare cities</a> on the report card.',
                        f'今週この路線で運行が乱れた時間帯と場所、そして{esc(field(C, "agency_short"))}の説明。<a href="../../report-card.html">成績表</a>で他都市と比べられます。')
                   + f'</p>{report.line_card(city, report.computed(city, week, lid))}</section>')
        if m["score"] is None:
            moments_html = ""
            trow = lambda d: d["lines"].get(lid, {})
            days_html = (f'<section><h2>{tr("Day by day", "日別")}</h2><p class="lede">{tr("What can be counted without timing: trips scheduled and trains seen.", "時刻を計らずに数えられるもの：運行予定と確認した列車。")}</p><div class="tbl"><table><thead><tr><th>{tr("Day", "日付")}</th><th>{tr("Trips scheduled", "運行予定")}</th>'
                         f'<th>{tr(esc(rw.capitalize()) + "s seen", "確認した列車")}</th><th>{tr("Coverage", "記録率")}</th></tr></thead><tbody>' +
                         "".join(f"<tr><td>{day_label(d['date'])}</td><td>{fmt_n(trow(d).get('sched_trips', 0))}</td><td>{fmt_n(trow(d).get('runs_seen', 0))}</td><td>{pct(d['completeness'])}</td></tr>" for d in reversed(week)) +
                         '</tbody></table></div></section>')
        else:
            moments_lede = tr(f"The longest waits and closest bunches this week. Waits are ranked by how much longer they ran than the timetable's gap. Each one opens the record {esc(C['feed_name'])} gave at the time.",
                              "今週最も長かった待ち時間と、最も詰まった間隔。待ち時間は、ダイヤ上の間隔をどれだけ超えたかの順に並べています。それぞれ、当時のデータの記録を開けます。")
            moments_html = f'<section><h2>{tr("Worst moments", "今週の最悪の場面")}</h2><p class="lede">{moments_lede}</p><div class="incidents">{inc_html}</div></section>'
            heads = (tr("Day", "日付"), tr("Grade", "評価"), tr("Score", "得点"), tr("Ran", "運行率"), tr("Extra wait", "余分な待ち時間"),
                     tr("Bunched", "間隔の詰まり"), esc(field(C, "delay_label")), tr("Alerts", "運行情報"), tr("Coverage", "記録率"))
            days_html = (f'<section><h2>{tr("Day by day", "日別")}</h2><div class="tbl"><table><thead><tr>{"".join(f"<th>{h}</th>" for h in heads)}</tr></thead><tbody>{"".join(drows)}</tbody></table></div></section>')
        dl_en = f" · {pct(m['delays'])} {C['delay_short']}" if m["delays"] is not None else ""
        dl_ja = f"・{field(C, 'delay_short')} {pct(m['delays'])}" if m["delays"] is not None else ""
        runs_line = tr(f"{fmt_n(m['trips'])} trips scheduled this week · {fmt_n(m['runs'])} {rw}s seen{dl_en} · {m['alerts']} service alert{'s' if m['alerts'] != 1 else ''}",
                       f"今週の運行予定 {fmt_n(m['trips'])}本・確認した列車 {fmt_n(m['runs'])}本{dl_ja}・運行情報 {m['alerts']}件")
        if m["score"] is None:
            hero = (f'<div class="hero" style="grid-template-columns:1fr"><div class="facts"><span class="big">{tr("Not graded", "評価対象外")}</span>'
                    f'<span class="muted">{esc(not_graded_why(m))} {runs_line}</span></div></div>')
            grade_html = ""
        elif pending:
            hero = (f'<div class="hero"><span class="grade ng" style="--g:{GRADE_COLOR["–"]}" aria-label="{tr("Not graded yet", "評価前")}">?</span>'
                    f'<div class="facts">{pending_facts(m["delivered"], m["excess_wait"], m["bunching"], n_full, due, "../../", m["gap"], "", due_date)}{waits_html(m, tz)}<span class="muted">{runs_line}</span></div></div>')
            grade_html = ""
        else:
            hero = (f'<div class="hero" style="--g:{GRADE_COLOR[m["grade"]]}"><span class="grade" aria-label="{tr("Grade", "評価")} {m["grade"]}">{m["grade"]}</span>'
                    f'<div class="facts">{hero_facts(m["score"], m["delivered"], m["excess_wait"], m["bunching"], "../../", breakdown({lid: m}), m["gap"], "", explain=False, longwait=m.get("longwait"))}{waits_html(m, tz)}<span class="muted">{runs_line}</span></div></div>')
            grade_html = (f'<section><h2>{tr("How the grade adds up", "評価の内訳")}</h2><div class="tbl"><table><thead><tr><th>{tr("Measure", "指標")}</th><th>{tr("This week", "今週")}</th>'
                          f'<th style="text-align:left">{tr("What it counts", "内容")}</th><th>{tr("On its own", "単独の得点")}</th><th>{tr("Adds to the score", "得点への加算")}</th></tr></thead><tbody>{comp_rows}</tbody></table></div>'
                          f'<p class="source">{wnote}</p></section>')
        body = f"""
<p class="eyebrow">{esc(eyebrow)}</p>
<h1 style="text-shadow:0 0 18px {L['color']}">{title_html(L)}</h1>{f'<p class="local" lang="ja">{esc(L["local"])}</p>' if L.get("local") and not i18n.ja() else ''}
{hero}
{source_line(C, "../../")}
{grade_html}
{work_section(C, days, week, lid, m, pending)}
{rc_html}
{whole_html}
{hours_html}
{moments_html}
{history_html(days, [lid], L["color"], pending or m["score"] is None)}
{days_html}
{f'<section><h2>{tr("Service alerts", "運行情報")}</h2><div class="tbl"><table><thead><tr><th>{tr("Posted", "掲載")}</th><th style="text-align:left">{tr("Alert", "内容")}</th><th style="text-align:left">{tr("Impact", "影響")}</th></tr></thead><tbody>{al_html}</tbody></table></div></section>' if al_html else ''}"""
        open(os.path.join(out, slug, lid, "index.html"), "w", encoding="utf-8").write(page(f"{line_title(L)} · {cname} · Timetable Test", body, "../../", ctx,
                                                                         [crumb_city, (line_title(L), None)], "", cities, upd, path=f"{slug}/{lid}/index.html"))

    # ---- incident receipts ----
    ev_src = os.path.join(root, "incidents", cid)
    names = {}
    for d in week:
        names.update(d.get("names", {}))
    feed = field(C, "feed_name")
    Feed = feed[0].upper() + feed[1:]
    for inc in (i for v in linked.values() for i in v):
        L = BY_ID[inc["line"]]
        di = inc["id"][:10]
        ev = os.path.join(ev_src, inc["id"] + ".json")
        snaps_html = ""
        if os.path.exists(ev):
            if not dre:
                shutil.copy(ev, os.path.join(out, "data", slug, "evidence", inc["id"] + ".json"))
            E = json.load(open(ev, encoding="utf-8"))
            rows = []
            first_seen, last_seen = {}, {}
            for snap in E["snapshots"]:
                for t in snap["trains"]:
                    first_seen.setdefault(t[0], snap["t"])
                    last_seen[t[0]] = snap["t"]
            for snap in E["snapshots"]:
                sec = snap["t"] - E["base"]
                if not (inc["from"] - 120 <= sec <= inc["to"] + 120):
                    continue
                snap_tr = {t[0]: t for t in snap["trains"] if t[0] in inc["runs"]}

                def cell(rn):
                    if rn in snap_tr:
                        nxt = esc(names.get(str(snap_tr[rn][2]), snap_tr[rn][2]))
                        return tr(f'next stop {nxt}', f'次は{nxt}') + (tr(" · flagged delayed", "・遅延表示") if snap_tr[rn][4] else "")
                    if snap["t"] < first_seen.get(rn, 1e18):
                        return f'<span class="muted">{tr("not in service yet", "運行開始前")}</span>'
                    if snap["t"] > last_seen.get(rn, -1):
                        return f'<span class="muted">{tr("trip finished", "運行終了")}</span>'
                    return f'<span class="muted">{tr("not in the feed", "データになし")}</span>'
                rows.append(f"<tr><td>{cks(di, sec)}</td><td>{cell(inc['runs'][0])}</td><td>{cell(inc['runs'][1])}</td></tr>")
            step = max(1, len(rows) // 14)
            shown = rows[::step][:16]
            r0, r1 = inc["runs"][0], inc["runs"][1]
            ths = (tr("Snapshot", "時刻"), tr(f"{rw.capitalize()} {esc(r0)} (before)", f"{esc(run_ja(r0))}（前）"), tr(f"{rw.capitalize()} {esc(r1)} (after)", f"{esc(run_ja(r1))}（後）"))
            link = f"<a href='../../{dre}data/{slug}/evidence/{inc['id']}.json'>{inc['id']}.json</a>"
            snaps_html = (f"<div class='tbl snap'><table><thead><tr>{''.join(f'<th>{h}</th>' for h in ths)}</tr></thead><tbody>{''.join(shown)}</tbody></table></div>"
                          f"<p class='muted' style='font-size:13px'>"
                          + tr(f"Showing {len(shown)} of {len(rows)} snapshots in the gap. The full record, every train on the line minute by minute, is in {link}.",
                               f"この間の記録{len(rows)}件のうち{len(shown)}件を表示。路線の全列車を1分ごとに記録した完全版は {link} にあります。") + "</p>")
        st_, tw_, lt_ = esc(inc['station_name']), esc(inc['toward']), line_title(L)
        gap, sg = gap_min(inc['gap_s']), gap_min(inc['sched_gap_s'])
        r0, r1 = inc['runs'][0], inc['runs'][1]
        if inc["kind"] == "gap":
            what = tr("Long wait", "長い待ち")
            head = tr(f"{gap} with no {train_of(L)}", f"{gap}間、{lt_}の電車なし")
        else:
            what = tr("Bunched trains", "間隔の詰まり")
            head = tr(f"Two {train_of(L, True)} {'in the same minute' if inc['gap_s'] < 60 else gap + ' apart'}",
                      f"{lt_}の電車2本が{'同じ1分以内に' if inc['gap_s'] < 60 else gap + '差で'}到着")
        lede = tr(f"At <b>{st_}</b>, toward {tw_}, between {ck(di, inc['from'])} and {ck(di, inc['to'])}. The schedule called for a train every {sg}.",
                  f"<b>{st_}</b>駅（{tw_}方面）、{ck(di, inc['from'])}〜{ck(di, inc['to'])}。ダイヤ上は{sg}ごとの予定でした。")
        collector = (tr("running the whole time", "この間ずっと稼働") if inc.get('covered', True)
                     else tr("missed some minutes nearby, see the record", "前後で一部記録が欠けています（記録を参照）"))
        rec = [(tr("Line", "路線"), f'<i class="swatch sm" style="--c:{L["color"]};display:inline-block;vertical-align:-3px;margin-right:6px"></i>{esc(lt_)}'),
               (tr("Station", "駅"), tr(f"{st_} (station {esc(inc['station'])})", f"{st_}（駅ID {esc(inc['station'])}）")),
               (tr("Direction", "方向"), tr(f"toward {tw_}", f"{tw_}方面")),
               (tr("Train before", "前の列車"), tr(f"{rw} {esc(r0)}, passed {cks(di, inc['from'])}", f"{esc(run_ja(r0))}、{cks(di, inc['from'])}に通過")),
               (tr("Train after", "後の列車"), tr(f"{rw} {esc(r1)}, passed {cks(di, inc['to'])}", f"{esc(run_ja(r1))}、{cks(di, inc['to'])}に通過")),
               (tr("Gap", "間隔"), tr(f"{gap} ({inc['gap_s']} s)", f"{gap}（{inc['gap_s']:,}秒）")),
               (tr("Scheduled gap", "予定間隔"), sg),
               (tr("Collector", "記録"), collector)]
        rec_html = "".join(f'<dt>{k}</dt><dd{" class=hl" if k == tr("Gap", "間隔") else ""}>{v}</dd>' for k, v in rec)
        tl_lede = tr(f"Each tick is a train at {st_} toward {tw_}. The two {rw}s either side of the {'gap' if inc['kind'] == 'gap' else 'bunch'} are labeled.",
                     f"目盛り1本が、{st_}駅（{tw_}方面）の電車1本です。{'空白' if inc['kind'] == 'gap' else '詰まり'}の前後の2本に番号を付けています。")
        said_lede = tr(f"{esc(Feed)} reports each train's next stop. A train has passed {st_} when its next stop moves past it.",
                       f"{esc(feed)}は各列車の次の停車駅を返します。次の停車駅が{st_}より先に変わった時点で、その列車は{st_}を通過したとみなします。")
        check = tr(f"Scheduled times come from {esc(C['schedule_name'])} for {day_label(di)}. Positions come from {esc(feed)}, polled once a minute. "
                   f"The raw records above are exactly what {esc(C.get('server_name', C['agency_short']))}'s servers returned. "
                   f'<a href="../../how.html">How the numbers are worked out</a>.',
                   f"予定時刻は{day_label(di)}の{esc(field(C, 'schedule_name'))}、位置は{esc(feed)}を1分ごとに取得したものです。"
                   f"上の記録は、{esc(C.get('server_name', C['agency_short']))}のサーバーが返したデータそのままです。"
                   f'<a href="../../how.html">数字の算出方法</a>')
        body = f"""
<p class="eyebrow">{what}{tr(" · ", "・")}{esc(cname)}{tr(" · ", "・")}{day_label(di)}</p>
<h1 style="font-size:clamp(36px,6vw,64px)">{esc(head)}</h1>
<p class="lede">{lede}</p>
<div class="receipt"><dl>{rec_html}</dl></div>
<section><h2>{tr("Scheduled against seen", "予定と実際")}</h2><p class="lede">{tl_lede}</p>
<div class="chart">{incident_timeline(inc, di, L['color'], tz, rw)}</div></section>
<section><h2>{tr(f"What {esc(feed)} said", f"{esc(feed)}の記録")}</h2><p class="lede">{said_lede}</p>{snaps_html}</section>
<section class="prose"><h3>{tr("Check it yourself", "自分で確かめる")}</h3><p>{check}</p></section>"""
        open(os.path.join(out, slug, "incident", inc["id"] + ".html"), "w", encoding="utf-8").write(page(f"{what}, {lt_} · {cname} · Timetable Test", body, "../../", ctx,
             [crumb_city, (lt_, f"{slug}/{inc['line']}/index.html"), (what, None)], "", cities, upd, path=f"{slug}/incident/{inc['id']}.html"))

    # ---- downloads (written once, by the English build; the Japanese pages link to the same files) ----
    for d in ([] if dre else week):
        shutil.copy(os.path.join(root, "days", cid, d["date"] + ".json"), os.path.join(out, "data", slug, d["date"] + ".json"))
        buf = io.StringIO(); w = csv.writer(buf)
        w.writerow(["date", "line", "scheduled_trips", "scheduled_station_stops", "stops_matched", "ran_pct", "extra_wait_min", "gaps_measured", "gaps_bunched",
                    "bunched_pct", "runs_seen", "runs_delayed", "alerts", "collector_coverage_pct", "score", "grade",
                    "long_waits_seen", "long_waits_in_timetable", "worst_wait_min", "long_waits_not_promised", "long_wait_directions"])
        for L in LINES:
            if L["id"] not in d["lines"]:
                continue
            x, dm = d["lines"][L["id"]], measures([d], L["id"])
            w.writerow([d["date"], L["id"], x["sched_trips"], x["del_den"], x["del_num"], f"{dm['delivered'] * 100:.2f}" if dm["delivered"] is not None else "",
                        f"{dm['excess_wait']:.2f}" if dm["excess_wait"] is not None else "", x["bunch_den"], x["bunch_n"],
                        f"{dm['bunching'] * 100:.2f}" if dm["bunching"] is not None else "", x["runs_seen"], x["runs_delayed"], len(x.get("alerts", [])),
                        f"{d['completeness'] * 100:.2f}", f"{dm['score']:.1f}" if dm["score"] is not None and not pending else "", "" if pending else dm["grade"],
                        *(x.get("long_waits") or ["", ""]), f"{x['worst_wait']['g'] / 60:.1f}" if x.get("worst_wait") else "",
                        (x.get("long_waits") or [0, 0, ""])[2] if len(x.get("long_waits") or []) > 2 else "", x.get("lw_dirs", "")])
        open(os.path.join(out, "data", slug, d["date"] + ".csv"), "w", encoding="utf-8").write(buf.getvalue())

    return {"city": city, "score": cscore, "grade": cgrade, "span": span, "week": week, "n_lines": len(LINES),
            "pending": pending, "n_full": n_full, "due": due, "due_date": due_date, "per": per, "gap": cgap}


def write_previews(out, rows, ranked):
    """The link-preview pictures: one per city, one for the home page. A failure here never stops the site."""
    os.makedirs(os.path.join(out, "og"), exist_ok=True)
    try:
        for r in rows:
            C = r["city"].CITY
            og.city(os.path.join(out, "og", C["slug"] + ".png"), C["name"], C["system"], r["span"],
                    r["grade"], r["score"], every(r["gap"]) if r["gap"] else "", GRADE_COLOR["–" if r["pending"] else r["grade"]],
                    pending_due=r["due"] if r["pending"] else None)
        def days(r):
            out_ = []
            for d in r["week"]:
                sc = city_grade({L["id"]: measures([d], L["id"]) for L in r["city"].LINES})
                out_.append((grade(sc) if sc is not None else "", GRADE_COLOR[grade(sc)]))
            return out_
        og.home(os.path.join(out, "og", "home.png"), [(r["city"].CITY["name"], r["grade"], GRADE_COLOR[r["grade"]], days(r)) for r in ranked])
    except Exception as e:
        print(f"link preview pictures failed: {e}", flush=True)


def best_worst(graded):
    """The best and worst single lines across every graded city this week, for the home page."""
    pool = [(r, L, r["per"][L["id"]]) for r in graded for L in r["city"].LINES
            if r["per"][L["id"]]["score"] is not None and r["per"][L["id"]]["trips"] >= MIN_TRIPS]
    if len(pool) < 2:
        return ""
    pool.sort(key=lambda x: -x[2]["score"])

    def card(what, r, L, m):
        C = r["city"].CITY
        why = tr(f"{pct(m['delivered'])} of trains ran · {mins(m['excess_wait'])} extra wait" + (f" · scheduled {every(m['gap'])}" if m.get("gap") else ""),
                 f"運行率 {pct(m['delivered'])}・余分な待ち時間 {mins(m['excess_wait'])}" + (f"・予定は{every(m['gap'])}" if m.get("gap") else ""))
        return (f'<a class="award" href="{C["slug"]}/{L["id"]}/index.html" style="--c:{L["color"]}"><span class="what">{esc(what)}</span>'
                f'<span class="who"><i class="swatch" aria-hidden="true"></i>{esc(line_title(L))}</span>'
                f'<span class="val"><span class="grade" style="--g:{GRADE_COLOR[m["grade"]]}">{m["grade"]}</span> {score_label(m["score"])}{tr(" · ", "・")}{esc(city_name(C))}</span>'
                f'<span class="why">{esc(why)}</span><span class="go">{tr("See the line →", "路線を見る →")}</span></a>')
    return (f'<h3 class="sub">{tr("Lines this week", "今週の路線")}</h3><p class="lede">{tr("The best and worst single lines across every graded city.", "評価対象の全都市で、最も良い路線と最も悪い路線。")}</p>'
            f'<div class="awards">{card(tr("Best line", "最も良い路線"), *pool[0])}{card(tr("Worst line", "最も悪い路線"), *pool[-1])}</div>')


def better_service_body(ctx, live):
    """The full 'Ask for better service' page: every city's contacts, a message box, and where others do better."""
    order = [c for c, _ in ctx["rc_columns"] if c.CITY["id"] in ctx.get("ask", {})]
    lang = "ja" if i18n.ja() else "en"
    jump = "".join(f'<li><a href="#{c.CITY["id"]}">{esc(city_name(c.CITY))}</a></li>' for c in order)
    secs = []
    for c in order:
        C, cid = c.CITY, c.CITY["id"]
        cmp_ = speakup.comparisons(cid, ctx["ask_whole"][cid], ctx["speak"], lang, speakup.seed_of(cid, "all", ctx["through"][cid]), n=6)
        cmp_html = (f'<h3>{tr("Where other systems do better", "ほかの鉄道のほうが良い点")}</h3><ul class="ask-cmp">'
                    + "".join(f"<li>{esc(t)}</li>" for _, t in cmp_) + "</ul>") if cmp_ else ""
        secs.append(f'<section class="ask-city" id="{cid}"><h2>{esc(city_name(C))}</h2>'
                    f'<p class="lede">{esc(place(C["system"]))}{tr(" · ", "・")}<a href="{C["slug"]}/index.html">{tr("This week on Timetable Test", "Timetable Testの今週の結果")}</a></p>'
                    f'{speakup.box(c, ctx["ask"][cid], "", None, False)}{speakup.groups_html(cid)}{cmp_html}</section>')
    intro = tr("Each system here runs to a timetable it published itself. When service falls short of it, riders can say so. "
               "For every city: where to write, how to speak at board meetings, who oversees the agency, and how to reach elected officials. "
               "Each city has a message for every line, filled in with this week's numbers and written in a neutral tone. Edit it however you like.",
               "ここにある鉄道は、どれも自ら公表した時刻表で運行しています。時刻表どおりに走らなければ、利用者はそれを伝えることができます。"
               "都市ごとに、意見の送り先、理事会での発言の方法、事業者を監督する機関、議員への連絡方法をまとめました。"
               "各都市には、今週の数字を入れた路線ごとのメッセージがあります。自由に書き換えてください。")
    as_of = tr(speakup.CONTACTS["as_of"], speakup.CONTACTS["as_of_ja"])
    foot = tr(f'Contacts checked {esc(as_of)}. Every link goes to the agency or government body itself. If one is out of date, '
              f'<a href="corrections.html">tell us on the corrections page</a>.',
              f'連絡先は{esc(as_of)}時点で確認しました。リンクはすべて事業者や行政機関そのもののページです。古くなったものがあれば'
              f'<a href="corrections.html">訂正のページ</a>からお知らせください。')
    return f"""
<p class="eyebrow">{tr("Every city", "全都市")}</p><h1>{tr("Ask for better service", "改善を求める")}</h1>
<p class="lede">{intro}</p><ul class="ask-jump">{jump}</ul>
{"".join(secs)}
<section><h2>{tr("Examples from elsewhere", "ほかの都市の例")}</h2><p class="lede">{tr("Systems we don't grade yet that publish how they do, or pay riders back when they fall short.", "まだ評価していない都市で、成績を公表していたり、遅れたときに利用者に払い戻したりしている例です。")}</p>
{speakup.outside_html()}</section>
<p class="lede"><a href="report-card.html">{tr("Compare every city on the report card →", "成績表で全都市を比べる →")}</a></p>
<p class="source">{foot}</p>"""


def build_site(root, out, cfg, sample=False):
    """The English site in out/, then the Japanese site in out/ja/ (sharing the English data files and pictures)."""
    try:
        i18n.set_lang("en")
        _build_site(root, out, cfg, sample, "")
        i18n.set_lang("ja")
        _build_site(root, os.path.join(out, "ja"), cfg, sample, "../")
    finally:
        i18n.set_lang("en")
    return out


def localize(city, days, root=None):
    """On the Japanese site, station names in a city's own Japanese (Tokyo) instead of the feed's romanized ones."""
    get = getattr(city, "names_ja", None)
    if not (i18n.ja() and get and days):
        return days
    ja = get(root)
    days = copy.deepcopy(days)
    for d in days:
        en2ja = {}
        for sid, nm in list(d.get("names", {}).items()):
            if sid in ja:
                en2ja[nm] = ja[sid]
                d["names"][sid] = ja[sid]
        for L in d["lines"].values():
            if L.get("ref_station") in ja:
                L["ref_name"] = ja[L["ref_station"]]
        for i in d.get("incidents", []):
            i["station_name"] = ja.get(i["station"], i["station_name"])
            i["toward"] = en2ja.get(i["toward"], i["toward"])
    return days


def _build_site(root, out, cfg, sample, data_rel):
    # a city can start its record later than its first collected day (CITY["first_day"]), after a fix to how it's read
    found = {cid: localize(CITIES[cid], [d for d in load_days(root, cid) if d["date"] >= CITIES[cid].CITY.get("first_day", "")], root)
             for cid in ORDER}
    found = {cid: d for cid, d in found.items() if d}
    if not found:
        raise SystemExit("No scored days yet.")
    now = datetime.datetime.now(datetime.timezone.utc)
    ctx = {"sample": sample, "data_rel": data_rel,
           "updated": tr(f"{now:%b} {now.day}, {now:%Y}, {now:%H:%M} UTC", f"{now.year}年{now.month}月{now.day}日 {now:%H:%M} UTC")}
    # link previews: which cards will exist (drawn once the grades are known), where the site lives, and a date so
    # chat apps fetch the new picture after each nightly build instead of a cached one
    ctx["base"] = (cfg.get("site", {}).get("base_url") or "").rstrip("/")
    ctx["og"] = ({CITIES[cid].CITY["slug"] for cid in found} | {"home"}) if og.available() else set()
    ctx["og_stamp"] = datetime.date.today().strftime("%Y%m%d")
    ctx["built"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    ctx["next"] = next_update(now).strftime("%Y-%m-%dT%H:%M:%SZ")
    ctx["through"] = {cid: d[-1]["date"] for cid, d in found.items()}
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(out)
    # the report card needs every city's week before any city page is written
    scored = []
    for cid, days in found.items():
        city, week = CITIES[cid], days[-WINDOW:]
        cs = city_grade({L["id"]: measures(week, L["id"]) for L in city.LINES})
        comp = report.computed(city, week)
        comp["changes"] = report.timetable_changes(root, city, week)
        waiting = sum(1 for d in days if d.get("completeness", 0) >= FULL_DAY) < FIRST_GRADE_DAYS
        scored.append(((waiting, -(cs if cs is not None else -1)), cid, city, comp))
    # graded cities in league order, then the ones still waiting for their first grade
    ctx["rc_columns"] = [(city, dict(report.rows_for(city, comp), _waiting=key[0])) for key, cid, city, comp in sorted(scored)]
    # ask for better service: each city's figures, for the comparisons in every other city's message
    ctx["city_comp"] = {cid: comp for _, cid, _, comp in scored}
    ctx["speak"] = [speakup.city_facts(city, found[cid][-WINDOW:], comp, not key[0]) for key, cid, city, comp in sorted(scored)]
    ctx["ask"] = {}
    rows = [build_city(CITIES[cid], days, root, out, ctx) for cid, days in found.items()]
    live = [r["city"] for r in rows]
    live_names = {c.CITY["name"] for c in live}

    # ---- home ----
    graded = [r for r in rows if not r["pending"]]
    waiting = [r for r in rows if r["pending"]]
    ranked = sorted(graded, key=lambda r: -(r["score"] if r["score"] is not None else -1))
    league = []
    for k, r in enumerate(ranked, 1):
        C = r["city"].CITY
        lw = city_waits(r["per"])["long_waits"]
        sys_ = tr(f'{esc(C["system"])} · {r["n_lines"]} lines{" · trains " + every(r["gap"]) if r["gap"] else ""}'
                  f'{f" · {lw[0]} long waits" if lw else ""} · {esc(r["span"])}',
                  f'{esc(place(C["system"]))}・{r["n_lines"]}路線{"・電車は" + every(r["gap"]) if r["gap"] else ""}'
                  f'{f"・15分超の待ち{lw[0]}回" if lw else ""}・{esc(r["span"])}')
        league.append(f'<li class="live"><a class="row" href="{C["slug"]}/index.html"><span class="rank">{k}</span>'
                      f'<span class="city">{esc(city_name(C))}<span class="sys">{sys_}</span></span>'
                      f'<span class="grade gr" style="--g:{GRADE_COLOR[r["grade"]]}">{r["grade"]}</span><span class="sc">{"–" if r["score"] is None else format(r["score"], ".1f")}</span></a>'
                      f'<span class="days">{city_week_blocks(r["city"], r["week"])}</span></li>')
    soon_groups = [(region, [(n, sy) for n, sy in cs if n not in live_names]) for region, cs in SOON]
    soon_groups = [(region, cs) for region, cs in soon_groups if cs]
    due_txt = lambda r: tr(f'First grade expected {esc(r["due"])}{in_days(r["due_date"])}', f'最初の評価は{esc(r["due"])}の予定{in_days(r["due_date"])}')
    soon = ['<div class="coming">'] + ([
        f'<div><span class="region">{tr("Collecting now", "データ収集中")}</span><ul>' + "".join(
            f'<li><a href="{r["city"].CITY["slug"]}/index.html"><b>{esc(city_name(r["city"].CITY))}</b> {esc(place(r["city"].CITY["system"]))}</a>'
            f'<span class="due">{due_txt(r)}</span></li>' for r in waiting) + '</ul></div>'] if waiting else []) + [
        f'<div><span class="region">{esc(place(region))}</span><ul>' + "".join(f'<li><b>{esc(place(n))}</b> {esc(place(sy))}</li>' for n, sy in cs) + '</ul></div>'
        for region, cs in soon_groups] + ['</div>']
    n = len(graded)
    span = rows[0]["span"]
    extremes = best_worst(graded)
    if graded:
        lineup_lede = tr(f"{n} system{'s' if n != 1 else ''} so far, ranked by 7-day score, with each day's grade underneath. The rest join one at a time.",
                         f"現在{n}都市。7日間のスコア順に並べ、その下に1日ごとの評価を示しています。ほかの都市も順次加わります。")
    else:
        first_due = min(waiting, key=lambda r: r["due_date"])["due"]
        lineup_lede = tr(f"No system has a full week of data yet, so nothing is ranked. The first grades are expected {first_due}.",
                         f"まだ1週間分のデータがそろった都市がないため、順位はありません。最初の評価は{first_due}の予定です。")
    intro = tr("""Timetable Test checks rail systems against their own published schedules, every minute, and grades them on the same fixed scale.
Each grade comes from four things riders feel: trains that didn't run, extra time on the platform, trains bunched together, and long waits the timetable didn't promise.
A grade is earned against the system's own promise, not against other cities. Every claim links to the data behind it.""",
               "Timetable Testは、各都市の鉄道を自ら公表した時刻表と1分ごとに照らし合わせ、すべて同じ固定の基準で評価します。"
               "評価のもとになるのは、乗客が実感する4つのこと。走らなかった列車、ホームでの余分な待ち時間、運転間隔の詰まり、そしてダイヤにない長い待ちです。"
               "評価は他の都市との比較ではなく、その鉄道自身の約束に対するものです。すべての数字から、その根拠となるデータを確認できます。")
    rc_lede = tr("The conditions behind each grade, side by side: when and where service fell short, what each agency blamed, how old the system is, and how it's funded.",
                 "評価の背景にある条件を、都市ごとに並べました。いつ、どこで運行が乱れたか、事業者が挙げた原因、路線の古さ、そして財源。")
    soon_html = (f'<section><h2>{tr("Coming soon", "近日追加")}</h2><p class="lede">'
                 f'{tr("Each system starts showing a grade after its first full week of data.", "各都市は、1週間分のデータがそろった時点で評価の表示が始まります。")}</p>{"".join(soon)}</section>'
                 if soon_groups or waiting else "")
    coffee = tr(f'<a href="{KOFI}">Buy me a coffee</a> and I guarantee 100% on-time delivery of my gratitude. That&#39;s already better than most of the lineup.',
                f'<a href="{KOFI}">コーヒーを一杯おごって</a>くれたら、感謝の気持ちを100%定時でお届けします。それだけで、ランキングに並ぶ鉄道のほとんどより優秀です。')
    home = f"""
<p class="eyebrow">{esc(span)}{tr(" · 7-day ranking", "・7日間の順位") if graded else ""}</p>
<h1 class="neon3">{"".join(f"<span>{esc(t)}</span>" for t in (tr("Does the train", "電車は、"), tr("come when they", "時刻表どおりに"), tr("say it will?", "来るのか？")))}</h1>
<p class="lede">{intro}</p>
<section><h2>{tr("Lineup", "ランキング")}</h2><p class="lede">{lineup_lede}</p>
{f'<ol class="league">{"".join(league)}</ol>' if league else ''}{extremes}</section>
{history_all_html(graded, found)}
<section><h2>{tr("Report card", "成績表")}</h2><p class="lede">{rc_lede}</p>
<p class="lede"><a class="rc-cta" href="report-card.html">{tr("Open the report card →", "成績表を見る →")}</a></p></section>
{soon_html}
<p class="lede coffee">{coffee}</p>"""
    open(os.path.join(out, "index.html"), "w", encoding="utf-8").write(page("Timetable Test", home, "", ctx,
         desc=tr("Rail systems graded against their own schedules.", "鉄道を、自ら公表した時刻表と比べて評価します。"), cities=live, path="index.html"))
    if ctx["og"] and not data_rel:
        write_previews(out, rows, ranked)

    # ---- report card ----
    rc_intro = tr("""These are the conditions behind each grade with every city side by side. It explains. It is not a grade. The first rows come from our own data for this week.
Background and funding come from the sources linked in each cell. “Not published” means we found no public figure, not that the answer is zero.""",
                  "評価の背景にある条件を、全都市並べて示します。これは説明のためのもので、評価ではありません。最初の数行は、今週の私たち自身のデータです。"
                  "背景と財源は、各欄にリンクした出典によります。「公表なし」は、公開された数字が見つからなかったという意味で、ゼロという意味ではありません。")
    rc = f"""
<p class="eyebrow">{esc(span)}{tr(" · every city", "・全都市")}</p><h1>{tr("Report card", "成績表")}</h1>
<p class="lede">{rc_intro}</p>
<p class="rc-hint">{tr("Swipe the card sideways to compare cities →", "横にスワイプして都市を比べる →")}</p>{report.table(ctx["rc_columns"], None, "")}
<p class="lede" style="margin-top:24px"><a href="how.html">{tr("How the report card is put together", "成績表の作り方")}</a></p>"""
    open(os.path.join(out, "report-card.html"), "w", encoding="utf-8").write(page(tr("Report card · Timetable Test", "成績表・Timetable Test"), rc, "", ctx,
         [(tr("Report card", "成績表"), None)],
         tr("Every city's conditions side by side: service, causes, background and funding.", "全都市の条件を並べて比較：運行、原因、背景、財源。"), cities=live,
         path="report-card.html"))

    # ---- how we know ----
    cuts = "".join(f'<div><span class="grade" style="--g:{GRADE_COLOR[g]}">{g}</span>{(f"{c}+" if c else "under 60") if not i18n.ja() else (f"{c}点以上" if c else "60点未満")}</div>'
                   for c, g in GRADE_CUTS)
    cov_head = "".join(f"<th>{esc(city_name(r['city'].CITY))}</th>" for r in rows)
    dates = sorted({d["date"] for r in rows for d in r["week"]}, reverse=True)
    by = {(r["city"].CITY["id"], d["date"]): d["completeness"] for r in rows for d in r["week"]}
    cov_rows = "".join(f"<tr><td>{day_label(dt)}</td>" + "".join(f"<td>{pct(by.get((r['city'].CITY['id'], dt)), 2)}</td>" for r in rows) + "</tr>" for dt in dates)
    delay_defs = "".join(tr(f"<li><b>{esc(c.CITY['name'])}:</b> {esc(c.CITY['delay_label'].lower())}, the share {esc(c.CITY['delay_what'])}.</li>",
                            f"<li><b>{esc(city_name(c.CITY))}：</b>{esc(field(c.CITY, 'delay_label'))}。{esc(field(c.CITY, 'delay_what'))}。</li>") for c in live)
    per_city = "".join(
        f"<h3>{esc(city_name(c.CITY))}</h3><p><b>{tr('The schedule.', '時刻表。')}</b> {esc(field(c.CITY, 'schedule_note'))}</p>"
        f"<p><b>{tr('The trains.', '列車。')}</b> {esc(field(c.CITY, 'how_seen'))}</p>"
        f"<p><b>{tr('Limits.', '限界。')}</b> {esc(field(c.CITY, 'limits'))}</p><ul>" + "".join(f'<li><a href="{esc(u)}">{esc(t)}</a></li>' for t, u in c.CITY["sources"]) + "</ul>"
        for c in live)
    W = {k: int(v * 100) for k, v in WEIGHTS.items()}
    how = HOW_JA if i18n.ja() else HOW_EN
    how = how.format(delay_defs=delay_defs, cuts=cuts, cov_head=cov_head, cov_rows=cov_rows, per_city=per_city, MIN_TRIPS=MIN_TRIPS,
                     wd=W["delivered"], ww=W["wait"], wb=W["bunching"], wl=W["longwait"])
    open(os.path.join(out, "how.html"), "w", encoding="utf-8").write(page(tr("How we know · Timetable Test", "評価の根拠・Timetable Test"), how, "", ctx,
         [(tr("How we know", "評価の根拠"), None)], cities=live, path="how.html"))

    # ---- ask for better service ----
    open(os.path.join(out, "better-service.html"), "w", encoding="utf-8").write(page(tr("Ask for better service · Timetable Test", "改善を求める・Timetable Test"),
         better_service_body(ctx, live), "", ctx, [(tr("Ask for better service", "改善を求める"), None)],
         tr("Where riders can ask each agency for better service, with a message filled in with this week's numbers.",
            "各事業者に改善を求める窓口と、今週の数字を入れたメッセージ。"), cities=live, path="better-service.html"))

    # ---- corrections ----
    open(os.path.join(out, "corrections.html"), "w", encoding="utf-8").write(page(tr("Corrections · Timetable Test", "訂正・Timetable Test"), corrections_body(), "", ctx,
         [(tr("Corrections", "訂正"), None)], tr("Errors we found or were told about, and what we changed.", "見つかった誤りと、その訂正の記録。"), cities=live,
         path="corrections.html"))
    write_weekly(found, ctx, out)
    return out


# ---------- weekly summary and RSS feed ----------
SUMMARY_WEEKS = 8           # weeks kept in the summary page and the feed
MOVE_MIN = 5                # points a line's score must change by to be listed as a mover


def weekly_items(found):
    """One summary per finished Monday to Sunday week: each graded city's score and grade for that week and the week
    before, and the lines that moved most. Worked out from the scored days the same way as the current grade."""
    last = min(d[-1]["date"] for d in found.values())
    end = datetime.date.fromisoformat(last)
    end -= datetime.timedelta(days=(end.weekday() + 1) % 7)          # the last Sunday that every city has finished
    items = []
    for k in range(SUMMARY_WEEKS):
        sun = end - datetime.timedelta(days=7 * k)
        mon = sun - datetime.timedelta(days=6)
        prev = (mon - datetime.timedelta(days=7), mon - datetime.timedelta(days=1))
        cities, moves = [], []
        for cid, days in found.items():
            C = CITIES[cid]
            week = [d for d in days if mon.isoformat() <= d["date"] <= sun.isoformat()]
            before = [d for d in days if prev[0].isoformat() <= d["date"] <= prev[1].isoformat()]
            full = [d for d in days if d["date"] <= sun.isoformat() and d.get("completeness", 0) >= FULL_DAY]
            if len(week) < 5 or len(full) < FIRST_GRADE_DAYS:
                continue
            per = {L["id"]: measures(week, L["id"]) for L in C.LINES}
            sc = city_grade(per)
            if sc is None:
                continue
            per_b = {L["id"]: measures(before, L["id"]) for L in C.LINES} if len(before) >= 5 else {}
            sc_b = city_grade(per_b) if per_b else None
            cities.append((sc, C, sc_b))
            for L in C.LINES:
                a, b = per[L["id"]].get("score"), per_b.get(L["id"], {}).get("score")
                if a is not None and b is not None and abs(a - b) >= MOVE_MIN:
                    moves.append((a - b, C, L, b, a))
        if len(cities) >= 2:
            cities.sort(key=lambda x: -x[0])
            items.append({"mon": mon, "sun": sun, "cities": cities, "moves": sorted(moves, key=lambda x: -abs(x[0]))})
    return items


def week_label(it):
    a, b = it["mon"], it["sun"]
    return tr(f"Week of {a:%b} {a.day} to {b:%b} {b.day}, {b.year}", f"{b.year}年{a.month}月{a.day}日〜{b.month}月{b.day}日の週")


def week_html(it, rel):
    rows = "".join(
        f'<tr><td>{k}</td><td><a href="{rel}{C.CITY["slug"]}/index.html">{esc(city_name(C.CITY))}</a></td>'
        f'<td><span class="grade" style="--g:{GRADE_COLOR[grade(sc)]}">{grade(sc)}</span></td><td>{sc:.1f}</td>'
        f'<td>{"–" if sb is None else f"{sc - sb:+.1f}"}</td></tr>'
        for k, (sc, C, sb) in enumerate(it["cities"], 1))
    table = (f'<div class="tbl"><table><thead><tr><th>#</th><th>{tr("City", "都市")}</th><th>{tr("Grade", "評価")}</th>'
             f'<th>{tr("Score", "得点")}</th><th>{tr("vs the week before", "前週比")}</th></tr></thead><tbody>{rows}</tbody></table></div>')
    up = [m for m in it["moves"] if m[0] > 0][:5]
    down = [m for m in it["moves"] if m[0] < 0][:5]
    def li(m):
        dlt, C, L, b, a = m
        return (f'<li><a href="{rel}{C.CITY["slug"]}/{L["id"]}/index.html">{esc(line_title(L))}</a>{tr(", ", "・")}{esc(city_name(C.CITY))}{tr(": ", "：")}'
                f'{b:.0f} → {a:.0f} ({dlt:+.0f})</li>')
    mv = ""
    if up:
        mv += f'<h3>{tr("Biggest gains", "大きく上がった路線")}</h3><ul>{"".join(li(m) for m in up)}</ul>'
    if down:
        mv += f'<h3>{tr("Biggest drops", "大きく下がった路線")}</h3><ul>{"".join(li(m) for m in down)}</ul>'
    if not mv:
        mv = f'<p>{tr(f"No line moved by {MOVE_MIN} points or more.", f"{MOVE_MIN}点以上動いた路線はありません。")}</p>'
    return table + mv


def write_weekly(found, ctx, out):
    items = weekly_items(found)
    base = ctx.get("base", "")
    root = (base + "/ja") if i18n.ja() else base
    if items:
        body = (f'<p class="eyebrow">{tr("Weekly summary", "週のまとめ")}</p><h1>{esc(week_label(items[0]))}</h1>'
                f'<p class="lede">{tr("Each finished Monday to Sunday week: every graded system, its score that week and the week before, and the lines that moved most. Updated every Monday. ", "月曜〜日曜の週ごとに、評価済みの各鉄道の得点と前週からの変化、大きく動いた路線をまとめています。毎週月曜に更新。")}'
                f'<a href="feed.xml">{tr("Follow by RSS", "RSSで購読")}</a></p>{week_html(items[0], "")}')
        for it in items[1:]:
            body += f'<section><h2 id="{it["sun"].isoformat()}">{esc(week_label(it))}</h2>{week_html(it, "")}</section>'
    else:
        body = f'<h1>{tr("Weekly summary", "週のまとめ")}</h1><p class="lede">{tr("No finished week yet.", "まだ終わった週がありません。")}</p>'
    open(os.path.join(out, "week.html"), "w", encoding="utf-8").write(page(tr("Weekly summary · Timetable Test", "週のまとめ・Timetable Test"), body, "", ctx,
         [(tr("Weekly summary", "週のまとめ"), None)], tr("Every system's score for the week and the lines that moved most.", "各鉄道の週の得点と、大きく動いた路線。"),
         path="week.html"))
    # the feed: one entry per finished week, published the Monday after
    def entry(it):
        top = ", ".join(f"{city_name(C.CITY)} {grade(sc)} {sc:.1f}" for sc, C, _ in it["cities"][:3])
        pub = datetime.datetime.combine(it["sun"] + datetime.timedelta(days=1), datetime.time(12), datetime.timezone.utc)
        link = f'{root}/week.html#{it["sun"].isoformat()}'
        desc = html.escape(week_html(it, root + "/"))
        return (f"<item><title>{esc(week_label(it))}: {esc(top)}</title><link>{esc(link)}</link>"
                f'<guid isPermaLink="false">timetable-test-{"ja-" if i18n.ja() else ""}{it["sun"].isoformat()}</guid>'
                f"<pubDate>{pub.strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate><description>{desc}</description></item>")
    feed = (f'<?xml version="1.0" encoding="utf-8"?>\n<rss version="2.0"><channel><title>{esc(tr("Timetable Test: weekly summary", "Timetable Test：週のまとめ"))}</title>'
            f'<link>{esc(root)}/week.html</link><description>{esc(tr("Rail systems graded against their own published timetables, one summary a week.", "鉄道を自ら公表した時刻表と比べて評価。週に1回のまとめ。"))}</description>'
            f'<language>{"ja" if i18n.ja() else "en"}</language>{"".join(entry(it) for it in items)}</channel></rss>\n')
    open(os.path.join(out, "feed.xml"), "w", encoding="utf-8").write(feed)


CORRECTIONS = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "corrections.json"), encoding="utf-8"))


def corrections_body():
    mail = CORRECTIONS["contact"]
    link = f'<a href="mailto:{esc(mail)}">{esc(mail)}</a>'

    def when(e):
        y, m = (int(x) for x in e["date"].split("-")[:2])
        d = e["date"].split("-")[2] if e["date"].count("-") == 2 else None
        if i18n.ja():
            return f"{y}年{m}月" + (f"{int(d)}日" if d else "")
        return (f"{datetime.date(y, m, int(d)):%B} {int(d)}, {y}" if d else f"{datetime.date(y, m, 1):%B} {y}")
    items = "".join(f'<li><span class="when">{when(e)}{tr(" · ", "・") + esc(city_name(CITIES[e["city"]].CITY)) if e.get("city") in CITIES else ""}</span>{esc(tr(e["en"], e.get("ja")))}</li>'
                    for e in CORRECTIONS["entries"])
    log = f'<ol class="corr">{items}</ol>' if items else f'<p>{tr("No corrections yet.", "訂正はまだありません。")}</p>'
    if i18n.ja():
        return f"""
<p class="eyebrow">訂正</p><h1>訂正</h1>
<div class="prose">
<p class="lede">このサイトの数字はすべて、各事業者自身が公表している時刻表とリアルタイムの列車データから算出しています。おかしな点があれば教えてください。訂正はすべて、日付と変更内容とともに下に記録します。</p>
<h3>誤りを報告する</h3>
<p>{link} までメールでお知らせください（英語・日本語どちらでも構いません）。ページのリンク、どこがおかしいか、そしてそれを示すもの（事業者のお知らせ、発車案内の写真、ご自身の乗車記録など）があれば添えてください。報告はすべて、元の記録と照らし合わせて確認します。</p>
<h3>確認したあと</h3>
<p>こちらの誤りであれば、修正し、影響を受けた日を採点し直し、ここに記録します。事業者自身の時刻表やリアルタイムデータが誤っていた場合も、ここに記載します。それが乗客に示されていた情報だからです。</p>
<h3>誤りではないもの</h3>
<p>基準の違いは誤りではありません。事業者によっては、5分遅れの列車を定時とみなすこともあります。このサイトでは、すべての都市に同じ公開された基準を使っています（<a href="how.html">評価の根拠</a>）。それは定義の違いで、どちらも正しいことがあります。</p>
<h3>訂正の記録</h3>
</div>{log}"""
    return f"""
<p class="eyebrow">Corrections</p><h1>Corrections</h1>
<div class="prose">
<p class="lede">Every number on this site comes from the agencies' own published timetables and live train data. If something looks wrong, we want to know. Every correction is logged below, with the date and what changed.</p>
<h3>Report an error</h3>
<p>Email {link} with the page link, what looks wrong, and anything that shows it: an agency notice, a photo of a departure board, your own trip. Every report is checked against the raw records.</p>
<h3>What happens next</h3>
<p>If the error is ours, we fix it, rescore the days it affected, and log it here. If the agency's own timetable or live data was wrong, we log that here too, because that is what riders were shown.</p>
<h3>What isn't an error</h3>
<p>Different rules aren't errors. An agency may count a train 5 minutes late as on time. This site uses one published rule for every city (<a href="how.html">How we know</a>). That's a difference in definitions, and both can be right.</p>
<h3>Correction log</h3>
</div>{log}"""


HOW_EN = """
<p class="eyebrow">Method</p><h1>How we know</h1>
<div class="prose">
<p class="lede">Every grade comes from two public sources: what the agency scheduled and where its trains actually were. Nothing is estimated by hand and every number can be recomputed from the downloads.</p>
<h3>What we collect</h3>
<p><b>The schedule.</b> Every system here publishes its timetable as open data. We download it on the agency's own refresh cycle and keep each copy, so any day can be re-scored against the timetable that was in force.</p>
<p><b>The trains.</b> Once a minute, each agency's live feed reports every train in service and its next stop. We save every response.</p>
<p><b>Alerts.</b> Every 10 minutes, each agency's service alerts. Only significant unplanned disruptions count. Planned work and elevator outages do not.</p>
<p><b>Planned work.</b> Days when an agency posts planned work on a line are striped on that line's day blocks, and the line page lists the work, says whether the agency changed its timetable for it, and shows the grade without those days. The real grade always counts every day. Planned work is marked from October 2026 on, when we started recording it.</p>
<p><b>Long waits.</b> Part of the grade since November 2026, worth 10 points. At each line's busiest station, in each direction, while trains are scheduled: every wait of more than 15 minutes between trains that is also at least 5 minutes longer than the longest gap the timetable had at that time. A wait the timetable itself promised, like a late-night train every 20 minutes, doesn't count. The measure is how many such waits there were a day in each direction: none earns all 10 points, 10 or more earns none. A missed train on a line with a train every 2 minutes means a 4-minute wait. On a line with a train every 9 minutes it means 18. Trains that ran counts both as one missed train. This measure counts what riders actually stood through. Next to the grade we also show every wait over 15 minutes, next to how many the timetable has, and the longest wait of the week, which isn't graded.</p>
<p><b>Gaps in an agency's live data.</b> When the live data shows almost no trains in one direction of a line all day while the other direction runs normally, the trains ran but the data didn't show them. That direction isn't counted that day, for or against the line, and the line page says "no data" on that day.</p>
<h3>When a train counts as seen</h3>
<p>When a train’s next stop changes from A to B, it has just passed A. Stations skipped between two polls are filled in from the scheduled stop order. A train’s direction comes from the order of the stops it passes, because some feeds change a train’s direction code partway through a trip. Terminal stations are left out because trains appear and disappear there. Feeds often first show a train a stop or two after it leaves the terminal, so those stops are counted when it first appears. When a train drops out of the feed with only the terminal left ahead, the last stop before the terminal is counted too.</p>
<h3>The measures</h3>
<p><b>Trains ran.</b> At every station, each scheduled train is matched to a train seen between 5 minutes early and 15 minutes late. Each seen train matches once. Extra unscheduled trains do not make up for missing ones.</p>
<p><b>Extra wait.</b> For someone arriving at a random moment, the average wait is the sum of each gap squared, divided by twice the total time. We work that out for the trains seen and for the schedule, hour by hour, and report the difference in minutes. Long gaps make it grow fast, which is how riders feel them.</p>
<p><b>Bunching.</b> The share of gaps between trains shorter than a quarter of the scheduled gap. Any gap under a minute also counts. Lines that never schedule 3 or more trains at once in a direction, such as short shuttles, are not graded on bunching.</p>
<p><b>Worst moments.</b> A gap is listed among a line's worst moments when it is at least twice the longest scheduled gap it overlaps, and at least 10 minutes.</p>
<p><b>On time to the exact timetable.</b> Shown on the report card, never graded: the share of scheduled station stops that had a train within 1 minute early to 5 minutes late of the exact time in the agency's own timetable. Missing trains count as not on time. Positions are checked once a minute, so this is accurate to about a minute.</p>
<p><b>Delays.</b> Each agency reports lateness its own way, so delays are shown but never graded:</p>
<ul>{delay_defs}</ul>
<h3 id="the-grade">The grade</h3>
<p>Each measure earns 0 to 100 points on a fixed scale. Trains ran: 80% earns 0 and 99% earns 100. Extra wait: 5 minutes earns 0 and half a minute earns 100. Bunching: 25% of gaps earns 0 and 2% earns 100. Long waits: 10 a day in each direction earns 0 and none earns 100.
The score weighs them {wd}% / {ww}% / {wb}% / {wl}%. If a line isn't graded on a measure, the others are reweighted.</p>
<div class="cuts">{cuts}</div>
<p>The scale is the same for every city and does not curve. A city's grade is its lines' scores weighted by scheduled station stops, so a short line counts for less than a long one. A line whose every stop is a terminal, like a two-station shuttle, has nothing in between to time and is not graded. Rankings use the last 7 days. A system gets its first grade after 7 full days of data. "Most improved" compares them with the 7 days before.</p>
<h3 id="schedule">How often trains are scheduled</h3>
<p>The grade measures whether a system keeps its own promise, so a system that schedules a train every 20 minutes and runs them all can grade as well as one that runs a train every 3. To keep that in view, every grade is shown with the promise itself: the typical scheduled gap between trains in one direction at the line's busiest station, 7:00 to 19:00, from the timetable. For a whole city it's the middle line's gap. It is shown, never graded.</p>
<h3>This week's best and worst</h3>
<p>To appear in a city's "This week" cards, a line needs at least {MIN_TRIPS} scheduled trips in the week, so one bad day on a tiny line can't decide it.</p>
<h3>When the collector misses time</h3>
<p>If the collector goes more than 150 seconds without an answer, that stretch is left out of both sides: no scheduled trains are counted against the line and no gaps that span it are measured.</p>
<div class="tbl"><table><thead><tr><th>Day</th>{cov_head}</tr></thead><tbody>{cov_rows}</tbody></table></div>
<h3>The report card</h3>
<p>The <a href="report-card.html">report card</a> puts every city side by side, so the conditions behind a grade are easy to compare. It explains. It is not a grade.</p>
<ul><li><b>From our data:</b> the time of day and the station with the lowest share of trains that ran, the causes named in the agency's significant alerts (sorted into a few groups by keywords), and the share of missing trains with no alert posted on that line within half an hour. Hours come from the timetable itself. Timetable changes counts how often the agency's published timetable changed during the week, from the copies we keep each time it does. A timetable that keeps changing can lower the promise a grade is measured against, so it's shown next to every grade.</li>
<li><b>Background:</b> when the first line opened and its major rebuilds, whether other railways' trains share the track, the signal system, and the share of track under slow zones. Each value links to its source.</li>
<li><b>Funding:</b> the share of operating costs paid by fares, operating cost and subsidy per ride, and capital spending, in US dollars. US figures are from the National Transit Database, and others from the operators' own accounts, adjusted to the same rules (depreciation left out) where we can. The notes under the card list every adjustment.</li>
<li><b>Not published vs none:</b> "Not published" means we found no regular public figure. "None" or "No" means the source says the answer is zero. A city never gets credit for not publishing something.</li></ul>
<h3>What this can't see</h3>
<p>Positions are checked once a minute, so times are accurate to about a minute. The live feeds don't say how full each train is, so crowding isn't measured.</p>
<h2 style="margin-top:48px">City by city</h2>
{per_city}
</div>"""

HOW_JA = """
<p class="eyebrow">評価方法</p><h1>評価の根拠</h1>
<div class="prose">
<p class="lede">すべての評価は、2つの公開データから算出しています。事業者が予定したダイヤと、列車が実際にいた位置です。手作業の推定は一切なく、すべての数字はダウンロードできるデータから再計算できます。</p>
<h3>集めているデータ</h3>
<p><b>時刻表。</b>ここで扱う鉄道はすべて、時刻表をオープンデータとして公開しています。各事業者の更新周期に合わせてダウンロードし、すべての版を保存しているので、どの日もその日に有効だった時刻表で採点し直せます。</p>
<p><b>列車。</b>各事業者のリアルタイムデータは1分ごとに、運行中のすべての列車と次の停車駅を返します。その応答をすべて保存しています。</p>
<p><b>運行情報。</b>10分ごとに、各事業者の運行情報を取得します。数えるのは計画外の重大な運行障害だけで、計画工事やエレベーターの停止は含みません。</p>
<p><b>計画工事。</b>事業者が路線の計画工事を告知した日は、その路線の日ごとの評価に縞模様で示します。路線のページでは工事の内容、事業者が工事に合わせて時刻表を変えたかどうか、そしてその日を除いた評価を示します。実際の評価は常に全日を数えます。計画工事の記録は2026年10月からです。</p>
<p><b>長い待ち。</b>2026年11月から評価に含め、配分は10点です。各路線で最も列車の多い駅の両方向について、運行時間内に、列車の間隔が15分を超え、かつその時間帯のダイヤ上の最長間隔より5分以上長かった待ちを数えます。深夜の20分間隔のように、ダイヤ自体が示している待ちは数えません。指標は1日・片方向あたりの回数で、0回なら10点、10回以上なら0点です。2分ごとの路線で1本欠ければ待ちは4分、9分ごとの路線なら18分です。運行率ではどちらも「1本の欠便」ですが、この指標は利用者が実際に待った時間を数えます。評価の横には、15分を超えた待ちの全回数（ダイヤ上の回数と並べて）と、評価に含めない週の最長の待ちも表示します。</p>
<p><b>リアルタイムデータの欠落。</b>ある路線の片方向だけ、1日を通してリアルタイムデータにほとんど列車が表示されず、反対方向は通常どおりだった場合、列車は走っていてもデータに表示されていません。その日のその方向は、良くも悪くも数えず、路線のページのその日に「データなし」と表示します。</p>
<h3>列車を「確認した」とみなすとき</h3>
<p>列車の次の停車駅がAからBに変わったら、その列車はAを通過したばかりです。2回の取得の間に飛ばされた駅は、時刻表の停車順から補います。列車の方向は、通過した駅の順序から判断します。途中で方向コードが変わるデータがあるためです。終点の駅は、列車が現れたり消えたりする場所なので除いています。始発駅を出てから1〜2駅過ぎて初めてデータに現れることが多いため、その駅は列車が現れた時点で数えます。終点だけを残してデータから消えた列車は、終点の手前の駅も数えます。</p>
<h3>指標</h3>
<p><b>運行率。</b>各駅で、予定された列車を、5分早着から15分遅れまでの間に確認した列車と照合します。確認した列車は1回だけ照合します。予定外の列車が余分に走っても、走らなかった列車の穴埋めにはなりません。</p>
<p><b>余分な待ち時間。</b>ランダムな時刻に駅に来た人の平均待ち時間は、各運転間隔の2乗の合計を、全体の時間の2倍で割ったものです。これを、確認した列車と時刻表のそれぞれについて1時間ごとに計算し、その差を分で示します。長い間隔があると急に大きくなります。乗客の実感と同じです。</p>
<p><b>運転間隔の詰まり。</b>予定間隔の4分の1より短い運転間隔の割合です。1分未満の間隔もすべて数えます。短いシャトルのように、同じ方向に3本以上の列車が同時に走る予定のない路線は、この指標では評価しません。</p>
<p><b>最悪の場面。</b>重なっている予定間隔のうち最も長いものの2倍以上、かつ10分以上の間隔を、路線の最悪の場面として挙げます。</p>
<p><b>時刻表どおりの運行。</b>成績表に表示し、評価には含めません。予定された停車のうち、事業者自身の時刻表の時刻の1分前から5分後までに列車が来た割合です。来なかった列車は時刻どおりではないと数えます。位置は1分ごとに確認しているため、精度はおよそ1分です。</p>
<p><b>遅延。</b>遅れの報告方法は事業者ごとに違うため、遅延は表示だけで、評価には使いません。</p>
<ul>{delay_defs}</ul>
<h3 id="the-grade">評価</h3>
<p>各指標は、固定の基準で0〜100点を得ます。運行率：80%で0点、99%で100点。余分な待ち時間：5分で0点、30秒で100点。運転間隔の詰まり：間隔の25%で0点、2%で100点。長い待ち：1日・片方向あたり10回で0点、0回で100点。
スコアはそれぞれ{wd}%・{ww}%・{wb}%・{wl}%の重みで合計します。評価しない指標がある路線は、ほかの指標の重みを配分し直します。</p>
<div class="cuts">{cuts}</div>
<p>基準はすべての都市で同じで、相対評価ではありません。都市の評価は、各路線のスコアを予定の停車回数で重み付けしたものなので、短い路線は長い路線より比重が小さくなります。2駅だけのシャトルのように全駅が終点の路線は、途中で計測できる駅がないため評価しません。順位は直近7日間で決めます。各都市は、7日分のデータがそろった時点で最初の評価を受けます。「最も改善」は、その前の7日間と比べたものです。</p>
<h3 id="schedule">列車の予定本数</h3>
<p>評価は、その鉄道が自らの約束を守っているかを測るものです。そのため、20分ごとの予定ですべて走らせる鉄道は、3分ごとに走らせる鉄道と同じくらい良い評価になりえます。この点が見えるように、評価には必ず約束そのものを添えています。時刻表から求めた、路線で最も利用の多い駅における7時〜19時の片方向の標準的な予定間隔です。都市全体では中央の路線の間隔です。表示だけで、評価には使いません。</p>
<h3>今週の最良と最悪</h3>
<p>都市ページの「今週」のカードに載るには、その週に{MIN_TRIPS}本以上の運行予定が必要です。小さな路線のたった1日の不調で決まらないようにするためです。</p>
<h3>記録が途切れたとき</h3>
<p>記録が150秒以上応答を得られなかった場合、その時間帯は両方から除きます。予定の列車を路線の不利に数えることも、その時間をまたぐ間隔を測ることもしません。</p>
<div class="tbl"><table><thead><tr><th>日付</th>{cov_head}</tr></thead><tbody>{cov_rows}</tbody></table></div>
<h3>成績表</h3>
<p><a href="report-card.html">成績表</a>は全都市を並べて、評価の背景にある条件を比べやすくしたものです。これは説明のためのもので、評価ではありません。</p>
<ul><li><b>私たちのデータから：</b>運行率が最も低い時間帯と駅、事業者の重大な運行情報に書かれた原因（キーワードでいくつかに分類）、そして30分以内にその路線の運行情報が出ていなかった欠便の割合。運行時間は時刻表そのものから求めています。「時刻表の変更」は、その週に事業者の公表する時刻表が何回変わったかを、変更のたびに保存している版から数えたものです。時刻表が頻繁に変わると、評価の基準となる約束そのものが下がることがあるため、すべての評価と並べて示しています。</li>
<li><b>背景：</b>最初の路線の開業と大規模な改修、他社の列車が同じ線路を走るか、信号方式、徐行区間の割合。それぞれの値に出典をリンクしています。</li>
<li><b>財源：</b>運営費のうち運賃でまかなう割合、乗車1回あたりの運営費と補助、資本支出（米ドル）。米国の数字は全米交通データベース（NTD）から、それ以外は各事業者の決算資料から取り、できる限り同じ基準（減価償却費を除く）に調整しています。調整の内容はすべて表の下の注に記載しています。日本語版では、ドルの金額の横に円の目安も示しています。</li>
<li><b>「公表なし」と「なし」：</b>「公表なし」は、定期的に公開された数字が見つからなかったという意味です。「なし」は、出典によれば答えがゼロという意味です。公表しないことで有利になる都市はありません。</li></ul>
<h3>わからないこと</h3>
<p>位置は1分ごとに確認しているので、時刻の精度は約1分です。リアルタイムデータには各列車の混雑具合が含まれないため、混雑は測っていません。</p>
<h2 style="margin-top:48px">都市ごとの詳細</h2>
{per_city}
</div>"""
