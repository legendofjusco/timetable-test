"""Link previews: the picture a chat app or social site shows when someone pastes a Timetable Test link.
One 1200 x 630 image per city (its grade), and one for the home page (the lineup). Drawn with Pillow in the
site's own fonts; if Pillow isn't installed the site still builds, just without the pictures."""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.path.join(HERE, "data", "fonts")
W, H = 1200, 630
BG = (5, 6, 10)
INK, INK2, MUTED, PINK = (233, 236, 243), (170, 178, 195), (110, 119, 137), (255, 79, 216)

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except ImportError:                                 # pragma: no cover - the site builds without previews
    Image = None


def available():
    return Image is not None


def _display(size, weight=800):
    f = ImageFont.truetype(os.path.join(FONTS, "BigShouldersDisplay.ttf"), size)
    f.set_variation_by_axes([weight])
    return f


def _mono(size, bold=False):
    return ImageFont.truetype(os.path.join(FONTS, "IBMPlexMono-SemiBold.ttf" if bold else "IBMPlexMono-Medium.ttf"), size)


def _rgb(hex_):
    hex_ = hex_.lstrip("#")
    return tuple(int(hex_[i:i + 2], 16) for i in (0, 2, 4))


def _canvas():
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    for y in range(0, H, 4):                         # faint scanlines, like the site's dark glass
        d.line([(0, y), (W, y)], fill=(8, 9, 14))
    return im


def _glow(im, xy, text, font, color, core=(255, 255, 255), radius=(26, 9), anchor="la", mix=.55):
    """Neon text: two blurred halos in the color, then a pale core."""
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).text(xy, text, font=font, fill=color + (255,), anchor=anchor)
    for r in radius:
        im.paste(Image.new("RGB", im.size, color), (0, 0), layer.filter(ImageFilter.GaussianBlur(r)).getchannel("A").point(lambda a: int(a * .9)))
    tint = tuple(int(c * mix + 255 * (1 - mix)) for c in color) if core is None else core
    ImageDraw.Draw(im).text(xy, text, font=font, fill=tint, anchor=anchor)


def _fit(text, size, max_w, weight=800):
    f = _display(size, weight)
    while f.getlength(text) > max_w and size > 40:
        size -= 6
        f = _display(size, weight)
    return f


def _footer(d, left):
    d.text((60, H - 58), left, font=_mono(24), fill=INK2)
    d.text((W - 60, H - 58), "neon-avocado.com/transit", font=_mono(24), fill=MUTED, anchor="ra")


def city(path, name, system, span, grade, score, gap_txt, grade_hex, pending_due=None):
    """A city's card: its name, its grade glowing on the right, the score and the timetable's promise."""
    im = _canvas()
    d = ImageDraw.Draw(im)
    _glow(im, (60, 52), "TIMETABLE TEST", _display(40), PINK, radius=(14, 5))
    _glow(im, (60, 150), name.upper(), _fit(name.upper(), 150, 700), (255, 255, 255), core=INK, radius=(22, 6))
    d.text((64, 330), system, font=_mono(30, True), fill=INK2)
    d.text((64, 376), span, font=_mono(26), fill=MUTED)
    if gap_txt:
        d.text((64, 446), f"Scheduled: a train {gap_txt}", font=_mono(30), fill=INK)
    c = _rgb(grade_hex)
    if pending_due:
        _glow(im, (985, 290), "?", _display(380, 900), c, core=None, anchor="mm", mix=.4)
        d.text((985, 500), "Not graded yet", font=_mono(28, True), fill=INK, anchor="mm")
        d.text((985, 538), f"first grade {pending_due}", font=_mono(22), fill=MUTED, anchor="mm")
    else:
        _glow(im, (985, 280), grade, _display(400, 900), c, core=None, anchor="mm", mix=.72)
        d.text((985, 510), f"{score:.1f} / 100", font=_mono(34, True), fill=INK, anchor="mm")
    _footer(d, "Graded against its own timetable")
    im.save(path, optimize=True)


NEON = [(255, 79, 216), (47, 214, 255), (61, 255, 160), (255, 154, 58), (184, 140, 255), (255, 226, 58)]


def _tubes(im, top, bottom):
    """A band of neon tubes running the width of the card, like rail lines on a wall sign: one per color,
    gently weaving, with a few station dots. Abstract; not any city's map."""
    import math
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    n = len(NEON)
    lines = []
    for i, c in enumerate(NEON):
        base = top + (bottom - top) * (i + .5) / n
        pts = [(x, base + 5 * math.sin(x / 160 + i * .55)) for x in range(-20, W + 21, 10)]
        lines.append((c, pts))
        d.line(pts, fill=c + (255,), width=16, joint="curve")
    halo = layer.filter(ImageFilter.GaussianBlur(10))
    for _ in range(2):
        im.paste(halo, (0, 0), halo)
    d2 = ImageDraw.Draw(im)
    for i, (c, pts) in enumerate(lines):
        d2.line(pts, fill=c, width=6, joint="curve")
        d2.line(pts, fill=tuple(int(v * .4 + 255 * .6) for v in c), width=2)
        for k in range(2 + i % 2, len(pts) - 2, 23 + 4 * i):
            x, y = pts[k]
            d2.ellipse((x - 7, y - 7, x + 7, y + 7), fill=BG, outline=c, width=3)


def home(path, rows):
    """The home card: the question in three colors, the lineup with each city's week in grade blocks, and a band
    of neon tubes along the bottom. rows: (name, grade, grade color, [(day grade, day color), ...]), best first."""
    im = _canvas()
    _tubes(im, 462, 566)
    d = ImageDraw.Draw(im)
    _glow(im, (60, 44), "TIMETABLE TEST", _display(40), PINK, radius=(14, 5))
    big = _display(86)
    for i, (line, c) in enumerate(zip(("DOES THE TRAIN", "COME WHEN THEY", "SAY IT WILL?"), (NEON[1], NEON[0], NEON[2]))):
        _glow(im, (60, 118 + i * 98), line, big, c, core=None, radius=(16, 5), mix=.45)
    x0, x1, y = 690, W - 56, 112
    if rows:
        d.text((x0, y - 34), "THIS WEEK", font=_mono(20, True), fill=MUTED)
        for name, grade, grade_hex, days in rows[:4]:
            d.text((x0, y), name.upper(), font=_display(40), fill=INK)
            bw, gap = 38, 6
            for k, (g, hx) in enumerate(days[-7:]):
                bx, by = x0 + k * (bw + gap), y + 48
                if g:
                    d.rounded_rectangle((bx, by, bx + bw, by + 26), 5, fill=_rgb(hx))
                    d.text((bx + bw / 2, by + 13), g, font=_display(22, 800), fill=BG, anchor="mm")
                else:
                    d.rounded_rectangle((bx, by, bx + bw, by + 26), 5, outline=(42, 48, 64), width=2)
            _glow(im, (x1, y + 42), grade, _display(84, 900), _rgb(grade_hex), core=None, anchor="rm", radius=(16, 5), mix=.72)
            y += 92
    else:
        d.text((x0, y), "First grades soon", font=_mono(28), fill=INK2)
    d.text((60, H - 46), "Rail systems vs their own timetables", font=_mono(22), fill=INK2)
    d.text((W - 60, H - 46), "neon-avocado.com/transit", font=_mono(22), fill=MUTED, anchor="ra")
    im.save(path, optimize=True)
