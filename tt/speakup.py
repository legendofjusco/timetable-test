"""Ask for better service: where riders can write to, and a message filled in with a line's own numbers.

The contacts are in tt/data/contacts.json, every one a link to the agency or government body itself.
The message is plain and neutral: what we measured against the agency's own timetable, where other systems do
better (from our own data and the report card, plus a few sourced examples from elsewhere), and what to ask for.

The message is written in the language the agency reads: Japanese for Tokyo and Yokohama on the Japanese site,
English everywhere else. Nothing is ever sent from this site. The button copies the text and opens the agency's form.
"""
import html
import json
import os

from . import i18n
from .i18n import tr

HERE = os.path.dirname(os.path.abspath(__file__))
CONTACTS = json.load(open(os.path.join(HERE, "data", "contacts.json"), encoding="utf-8"))
DEFAULT_BASE = "https://neon-avocado.com/transit"

# what riders are given at stations (the report card's "Times given to riders" row), as a kind we can compare
RIDER_KIND = {"chicago": "range", "newyork": "key_stops", "tokyo": "exact", "washington": "frequency",
              "sanfrancisco": "exact", "boston": "frequency", "yokohama": "exact", "sydney": "mixed"}
JA_CITIES = ("tokyo", "yokohama")
MIN_MISSING = 50           # missed station stops before "how many had no alert" means anything


def esc(x):
    return html.escape(str(x), quote=True)


def has(cid):
    return cid in CONTACTS["cities"]


def contact(cid):
    return CONTACTS["cities"][cid]


def _l(lang, en, ja):
    return ja if lang == "ja" else en


def _pct(x, nd=0):
    return f"{x * 100:.{nd}f}%"


def msg_lang(cid):
    """The message's language: the agency's own, Japanese only on the Japanese site (where station names are Japanese)."""
    return "ja" if i18n.ja() and cid in JA_CITIES else "en"


# ---------------------------------------------------------------- numbers
def city_facts(city, week, comp, graded):
    """The city-wide figures other cities' messages compare against."""
    num = den = 0
    for d in week:
        for L in city.LINES:
            x = d["lines"].get(L["id"])
            if x:
                num += x["del_num"]; den += x["del_den"]
    C = city.CITY
    ot = comp.get("ontime")
    return {"cid": C["id"], "graded": graded,
            "name": C["name"], "name_ja": i18n.CITY_JA.get(C["id"], C["name"]),
            "system": C["system"], "system_ja": i18n.PLACE_JA.get(C["system"], C["system"]),
            "delivered": num / den if den else None,
            "ontime": ot[0] / ot[1] if ot else None,
            "unexplained": comp["unexplained"] / comp["missing"] if comp.get("missing", 0) >= MIN_MISSING else None,
            "kind": RIDER_KIND.get(C["id"]),
            "allnight": bool(comp["hours"][1]) and comp["hours"][0] == comp["hours"][1]}


def line_facts(m, comp):
    """One line's figures (or the whole city's, with m from the city's own week)."""
    ot = comp.get("ontime")
    w = comp.get("weakest")
    return {"delivered": m.get("delivered"), "grade": m.get("grade"), "score": m.get("score"),
            "ontime": ot[0] / ot[1] if ot else None,
            "worst": comp.get("worst"),
            "weakest": (w[0], w[2] / w[1]) if w else None,
            "unexplained": comp["unexplained"] / comp["missing"] if comp.get("missing", 0) >= MIN_MISSING else None,
            "allnight": bool(comp["hours"][1]) and comp["hours"][0] == comp["hours"][1]}


# ---------------------------------------------------------------- comparisons
def _who(o, lang):
    return _l(lang, f'{o["system"]} in {o["name"]}', f'{o["name_ja"]}の{o["system_ja"]}')


def _list(names, lang):
    if lang == "ja":
        return "、".join(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _cap(t):
    return t[0].upper() + t[1:]


def candidates(cid, f, others, lang):
    """Every fact that shows another system doing better than this line, as (topic, system key, sentence).
    Our own numbers come only from graded cities. The rest come from the report card and from sourced examples."""
    out = []
    for o in others:
        if not o["graded"] or o["cid"] == cid:
            continue
        on = f["ontime"] is not None and o["ontime"] is not None and o["ontime"] >= f["ontime"] + .05
        dl = f["delivered"] is not None and o["delivered"] is not None and o["delivered"] >= f["delivered"] + .02
        if on and dl:
            out.append(("ontime", o["cid"], _l(lang, f'{_who(o, lang)} ran a train at {_pct(o["delivered"], 1)} of scheduled station stops over its latest week, '
                                                     f'and {_pct(o["ontime"])} were within 1 minute early to 5 minutes late of the timetable.',
                                               f'{_who(o, lang)}は、直近1週間で予定された停車の{_pct(o["delivered"], 1)}に列車が来て、'
                                               f'{_pct(o["ontime"])}が時刻表の1分前から5分後までに収まりました。')))
        elif on:
            out.append(("ontime", o["cid"], _l(lang, f'{_who(o, lang)} had a train within 1 minute early to 5 minutes late of the timetable at {_pct(o["ontime"])} of scheduled stops over its latest week.',
                                               f'{_who(o, lang)}は、直近1週間で予定停車の{_pct(o["ontime"])}に、時刻表の1分前から5分後までに列車が来ました。')))
        elif dl:
            out.append(("delivered", o["cid"], _l(lang, f'{_who(o, lang)} ran a train at {_pct(o["delivered"], 1)} of scheduled station stops over its latest week.',
                                                  f'{_who(o, lang)}は、直近1週間で予定された停車の{_pct(o["delivered"], 1)}に列車が来ました。')))
        if f["unexplained"] is not None and o["unexplained"] is not None and o["unexplained"] <= f["unexplained"] - .15:
            out.append(("alerts", o["cid"], _l(lang, f'At {_who(o, lang)}, {_pct(o["unexplained"])} of missed station stops had no service alert posted over its latest week.',
                                               f'{_who(o, lang)}では、直近1週間で走らなかった停車のうち運行情報が出ていなかったのは{_pct(o["unexplained"])}でした。')))
        if o.get("allnight") and not f.get("allnight"):
            out.append(("hours", o["cid"], _l(lang, f'{_who(o, lang)} runs all night on every line, by its own timetable.',
                                              f'{_who(o, lang)}は、時刻表上、全路線が終夜運行です。')))
    mine = RIDER_KIND.get(cid)
    if mine in ("range", "frequency", "mixed"):
        what = {"range": _l(lang, "a range, such as \"every 8 to 12 minutes\"", "「8〜12分ごと」のような幅"),
                "frequency": _l(lang, "how often trains come", "運転間隔"),
                "mixed": _l(lang, "exact times on some lines and only how often trains come on others", "一部の路線は正確な時刻、ほかは運転間隔")}[mine]
        short = _l(lang, contact(cid)["short"], contact(cid)["short_ja"])
        for o in others:
            if o["kind"] == "exact" and o["cid"] != cid:
                out.append(("times", o["cid"], _l(lang, f'{_who(o, lang)} gives riders exact departure times at its stations. {_cap(short)} gives {what}.',
                                                  f'{_who(o, lang)}は、駅で正確な発車時刻を示しています。{short}が示しているのは{what}です。')))
    for x in CONTACTS["outside"]:
        if x.get("cid") != cid:
            for t in x["topics"]:
                out.append((t, x.get("cid") or x["id"], x["short_ja" if lang == "ja" else "short"]))
    return out


def weak_topics(cid, f):
    """What this line most needs, in order: the asks and the examples follow it."""
    out = []
    if f["ontime"] is not None and f["ontime"] < .9:
        out.append("ontime")
    if f["delivered"] is not None and f["delivered"] < .97:
        out.append("delivered")
    if f["unexplained"] is not None and f["unexplained"] > .25:
        out.append("alerts")
    if RIDER_KIND.get(cid) in ("range", "frequency", "mixed"):
        out.append("times")
    return out


def comparisons(cid, f, others, lang, seed, n=4):
    """A few examples for this line: one for each thing it most needs, picked at random among the systems that do it
    better (a different pick for each line, changing each day), plus one more good example from somewhere else.
    No system appears twice. Nothing when the line is doing well."""
    import random
    weak = weak_topics(cid, f)
    if not weak:
        return []
    rng = random.Random(seed)
    cands = candidates(cid, f, others, lang)
    used, out = set(), []
    for t in weak:
        pool = [c for c in cands if c[0] == t and c[1] not in used]
        if pool:
            c = rng.choice(pool)
            used.add(c[1]); out.append((c[0], c[2]))
    picked = {t for t, _ in out}
    extra = [c for c in cands if c[1] not in used and c[0] in set(weak) | {"hours"}]
    extra = [c for c in extra if c[0] not in picked] or extra       # something different from what's already there
    if extra and len(out) < n:
        c = rng.choice(extra)
        out.append((c[0], c[2]))
    return out[:n]


def seed_of(*parts):
    import hashlib
    return int(hashlib.md5(":".join(map(str, parts)).encode()).hexdigest()[:12], 16)


# ---------------------------------------------------------------- the message
def asks(cid, f, lang):
    short = _l(lang, contact(cid)["short"], contact(cid)["short_ja"])
    say = {"delivered": _l(lang, "run every train in its published timetable", "時刻表に載せた列車をすべて運行すること"),
           "ontime": _l(lang, "keep trains to the times in its timetable", "時刻表の時刻どおりに運行すること"),
           "alerts": _l(lang, "post a service alert whenever a scheduled train will not run", "予定の列車が走らないときは、必ず運行情報を出すこと"),
           "times": _l(lang, "give riders exact departure times at every station", "すべての駅で正確な発車時刻を示すこと")}
    order = ("delivered", "ontime", "alerts", "times")
    weak = weak_topics(cid, f)
    out = [say[t] for t in order if t in weak]
    if not out:
        out.append(_l(lang, "keep up this level of service and publish its own on-time figures every month",
                      "この水準を保ち、定時運行の数字を毎月公表すること"))
    return out[:3], short


def message(city, label, f, span, others, url, lang, pending, seed=0):
    """The text that goes in the box. label: the line's name in the message's language, or None for every line."""
    cid = city.CITY["id"]
    C = city.CITY
    items, short = asks(cid, f, lang)
    comp = comparisons(cid, f, others, lang, seed)
    b = "・" if lang == "ja" else "- "
    facts = []
    if f["delivered"] is not None:
        facts.append(_l(lang, f'{_pct(f["delivered"], 1)} of scheduled station stops had a train.',
                        f'予定された停車のうち、列車が来た割合：{_pct(f["delivered"], 1)}'))
    if f["ontime"] is not None:
        facts.append(_l(lang, f'{_pct(f["ontime"])} of scheduled stops had a train within 1 minute early to 5 minutes late of its time in the timetable.',
                        f'時刻表の時刻の1分前から5分後までに列車が来た割合：{_pct(f["ontime"])}'))
    if f["weakest"]:
        band = f["weakest"][0]
        band_ja = {"Early morning": "早朝", "Morning rush": "朝ラッシュ", "Midday": "日中", "Evening rush": "夕ラッシュ", "Evening": "夜", "Late night": "深夜"}.get(band, band)
        band_en = {"Early morning": "the early morning", "Morning rush": "the morning rush", "Midday": "midday", "Evening rush": "the evening rush",
                   "Evening": "the evening", "Late night": "late at night"}.get(band, band.lower())
        facts.append(_l(lang, f'The weakest time of day was {band_en}, when {_pct(f["weakest"][1], 1)} of scheduled trains ran.',
                        f'最も弱い時間帯：{band_ja}（運行率{_pct(f["weakest"][1], 1)}）'))
    if f["worst"] and f["worst"][2] < .98:
        facts.append(_l(lang, f'The weakest station was {f["worst"][1]}, where {_pct(f["worst"][2], 1)} of scheduled trains ran.',
                        f'最も弱い駅：{f["worst"][1]}（運行率{_pct(f["worst"][2], 1)}）'))
    if f["unexplained"] is not None:
        facts.append(_l(lang, f'{_pct(f["unexplained"])} of the missed station stops had no service alert posted.',
                        f'走らなかった停車のうち、運行情報が出ていなかった割合：{_pct(f["unexplained"])}'))
    if not pending and f["grade"] and f["score"] is not None:
        facts.append(_l(lang, f'The grade for the week was {f["grade"]} ({f["score"]:.1f} out of 100).',
                        f'今週の評価：{f["grade"]}（100点中{f["score"]:.1f}点）'))
    if lang == "ja":
        what = f"{label}" if label else C.get("system_ja") or i18n.PLACE_JA.get(C["system"], C["system"])
        lines = ["ご担当者様", "",
                 f"{what}の運行についてご連絡します。Timetable Test（neon-avocado.com/transit）が、{span}の運行を、{short}が公表している時刻表と照らし合わせました。", ""]
        lines += [b + x for x in facts]
        if comp:
            lines += ["", "ほかの鉄道の例："] + [b + s for _, s in comp]
        lines += ["", "お願いしたいこと："] + [b + x for x in items]
        lines += ["", f"数字の詳細：{url}", "", "よろしくお願いいたします。"]
    else:
        what = f"service on the {label}" if label else f'{C.get("system_long") or C["system"]} service'
        lines = ["Hello,", "",
                 f"I am writing about {what}. Timetable Test (neon-avocado.com/transit) compares every scheduled train with "
                 f"{short}'s own published timetable. For {span}:", ""]
        lines += [b + x for x in facts]
        if comp:
            lines += ["", "Other systems show this can be done better:"] + [b + s for _, s in comp]
        lines += ["", f"I am asking {short} to:"] + [b + x for x in items]
        lines += ["", f"The numbers behind this message: {url}", "", "Thank you."]
    return "\n".join(lines)


def span_text(week, lang):
    import datetime
    a, z = (datetime.date.fromisoformat(week[0]["date"]), datetime.date.fromisoformat(week[-1]["date"]))
    if lang == "ja":
        return f"{a.month}月{a.day}日" if a == z else f"{a.month}月{a.day}日から{z.month}月{z.day}日まで"
    return f"{a:%b} {a.day}" if a == z else f"{a:%b} {a.day} to {z:%b} {z.day}"


# ---------------------------------------------------------------- the box
def box(city, options, rel, full_page_href, pending):
    """The message box. options: [(value, label, text)] with the whole city first."""
    cid = city.CITY["id"]
    c = contact(cid)
    short = tr(c["short"], c["short_ja"])
    lang = msg_lang(cid)
    data = json.dumps({v: t for v, _, t in options}, ensure_ascii=False).replace("</", "<\\/")
    opts = "".join(f'<option value="{esc(v)}">{esc(lbl)}</option>' for v, lbl, _ in options)
    note = ""
    if cid in JA_CITIES and not i18n.ja():
        note = (f'<p class="ask-note">{esc(c["short"][0].upper() + c["short"][1:])}\'s form is in Japanese. '
                f'<a href="{rel}ja/{city.CITY["slug"]}/index.html#ask" lang="ja">日本語のメッセージ</a> has the same message in Japanese.</p>')
    elif i18n.ja() and lang == "en":
        note = f'<p class="ask-note">{esc(short)}が読めるよう、メッセージは英語で作っています。</p>'
    more = (f'<p class="ask-more"><a href="{full_page_href}">{tr("More ways to ask: board meetings, oversight and elected officials →", "ほかの伝え方：理事会、監督機関、議員 →")}</a></p>'
            if full_page_href else "")
    return f"""<div class="ask-box" data-form="{esc(c['form'])}">
<label class="ask-pick">{tr("Line", "路線")} <select class="ask-line">{opts}</select></label>{note}
<textarea class="ask-msg" rows="16" lang="{lang}" aria-label="{tr('Message', 'メッセージ')}"></textarea>
<div class="ask-actions"><button type="button" class="ask-go">{tr(f"Copy and open the {esc(short)} form", f"コピーして{esc(short)}のフォームを開く")}</button>
<span class="ask-done" hidden>{tr("Copied. Paste it into the form.", "コピーしました。フォームに貼り付けてください。")}</span></div>
<p class="ask-fine">{tr("Edit it however you like. This site never sends anything for you.", "自由に書き換えてください。このサイトから何かが送信されることはありません。")}</p>{more}
<script type="application/json" class="ask-data">{data}</script></div>"""


def lede(city):
    c = contact(city.CITY["id"])
    short = tr(c["short"], c["short_ja"])
    return tr(f"Tell {esc(short)} what you'd like to see. Pick a line and a message fills in with its numbers from this week. "
              f"Copy it, and {esc(short)}'s own form opens.",
              f"{esc(short)}に、望むことを伝えましょう。路線を選ぶと、今週の数字が入ったメッセージができます。コピーすると、{esc(short)}のフォームが開きます。")


def groups_html(cid):
    c = contact(cid)
    heads = {"agency": ("The agency", "事業者"), "board": ("Board meetings and public comment", "理事会とパブリックコメント"),
             "oversight": ("Oversight", "監督機関"), "elected": ("Elected officials", "議員")}
    out = []
    for key, (en, ja) in heads.items():
        items = c["groups"].get(key, [])
        if not items:
            continue
        li = []
        for it in items:
            src = " ".join(f'<a class="src" href="{esc(u)}">{tr("source", "出典")}</a>' for _, u in it.get("sources", ()))
            li.append(f'<li><a href="{esc(it["url"])}">{esc(tr(it["name"], it["name_ja"]))}</a>'
                      f'<span class="d">{esc(tr(it["text"], it["text_ja"]))}{" " + src if src else ""}</span></li>')
        out.append(f'<div class="ask-group"><h3>{tr(en, ja)}</h3><ul>{"".join(li)}</ul></div>')
    return '<div class="ask-groups">' + "".join(out) + "</div>"


def outside_html():
    li = "".join(f'<li><b>{esc(tr(x["who"], x["who_ja"]))}</b> {esc(tr(x["fact"], x["fact_ja"]))} '
                 + " ".join(f'<a class="src" href="{esc(u)}" title="{esc(t)}">{tr("source", "出典")}</a>' for t, u in x["sources"]) + "</li>"
                 for x in CONTACTS["outside"] if not x.get("cid"))
    return f'<ul class="ask-out">{li}</ul>'


ASK_CSS = r"""
.ask-box{border:1px solid var(--line,#2a2f3a);border-radius:14px;padding:16px;margin:12px 0 8px;background:rgba(255,255,255,.02)}
.ask-pick{display:flex;gap:10px;align-items:center;font-size:14px;margin-bottom:10px}
.ask-pick select{background:#0f1117;color:inherit;border:1px solid #39404d;border-radius:8px;padding:6px 8px;font:inherit;max-width:100%}
.ask-msg{width:100%;box-sizing:border-box;background:#0b0d12;color:inherit;border:1px solid #39404d;border-radius:10px;padding:12px;font:14px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;resize:vertical;min-height:260px}
.ask-actions{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin-top:10px}
.ask-go{background:#4fe07a;color:#0b0d12;border:0;border-radius:999px;padding:10px 18px;font-family:inherit;font-size:15px;font-weight:600;line-height:1.2;cursor:pointer;box-shadow:0 0 18px rgba(79,224,122,.35)}
.ask-go:focus-visible{outline:2px solid #fff;outline-offset:2px}
.ask-done{color:#4fe07a;font-size:14px}
.ask-note,.ask-fine,.ask-more{font-size:13px;opacity:.85;margin:8px 0 0}
.ask-groups{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:18px;margin-top:14px}
.ask-group h3{font-size:15px;margin:0 0 6px}
.ask-group ul,.ask-out,.ask-cmp{list-style:none;padding:0;margin:0}
.ask-group li,.ask-out li,.ask-cmp li{margin:0 0 10px;font-size:14px;line-height:1.5}
.ask-group .d{display:block;opacity:.8}
.ask-out .src,.ask-group .src{font-size:12px;opacity:.75}
.ask-jump{display:flex;flex-wrap:wrap;gap:8px;list-style:none;padding:0;margin:10px 0 0}
.ask-jump a{display:inline-block;border:1px solid #39404d;border-radius:999px;padding:4px 12px;font-size:14px;text-decoration:none}
.ask-city{scroll-margin-top:16px}
"""

ASK_JS = r"""<script>
(function(){
  document.querySelectorAll('.ask-box').forEach(function(box){
    var data = JSON.parse(box.querySelector('.ask-data').textContent);
    var sel = box.querySelector('.ask-line'), ta = box.querySelector('.ask-msg');
    var done = box.querySelector('.ask-done');
    function fill(){ ta.value = data[sel.value] || ''; done.hidden = true; }
    sel.addEventListener('change', fill); fill();
    box.querySelector('.ask-go').addEventListener('click', function(){
      var ok = false;
      try { ta.focus(); ta.select(); ok = document.execCommand('copy'); } catch (e) {}
      if (!ok && navigator.clipboard) { try { navigator.clipboard.writeText(ta.value); ok = true; } catch (e) {} }
      done.hidden = !ok;
      window.open(box.getAttribute('data-form'), '_blank', 'noopener');
    });
  });
})();
</script>"""
