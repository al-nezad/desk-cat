"""Desk Cat control-center theme: palette, metrics, Nunito fonts and Pillow drawing primitives.

Everything visible in the settings window and the styled popup menu is drawn with Pillow:
- shapes (rounded rects, pills, circles, rings, soft shadows) are drawn 4x supersampled and reduced,
  so edges are anti-aliased (Tk canvas shapes are not);
- text is drawn at final pixel size from the bundled Nunito .woff2 files (Pillow's FreeType reads woff2;
  GDI/Tk cannot, so no TTF, no AddFontResourceEx and no font install are needed).

All layout numbers are logical px at 100 % scale (the approved mockup's CSS px). ``Theme(scale).S(v)``
converts to physical pixels. Licences: Nunito (SIL OFL 1.1, assets/fonts/LICENSE-OFL.txt), Hugeicons
free set (MIT, assets/LICENSE-hugeicons.txt).
"""
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .paths import APP_DIR, resource_path

try:
    from . import uiicons               # Graphics' Pillow-only Hugeicons rasteriser: icon(name, px, color)
except ImportError:                     # not merged yet: icons render blank, nothing else changes
    uiicons = None

SS = 4                                  # supersampling for shapes

# ------------------------------------------------------------------ palette (mockup :root tokens)
WIN = "#fffaf4"          # window background
SIDE = "#fbefe3"         # sidebar, segmented track
CARD = "#ffffff"
LINE = "#f0e2d3"
TEXT = "#3b2f28"
MUTED = "#8c7a6b"
ACCENT = "#f08a3c"
ACCENT_HOVER = "#e57a2b"
ACCENT_SOFT = "#fde3cc"
ACCENT_TEXT = "#b3561a"
TOGGLE_OFF = "#e6d9cc"
TILE_DARK = "#3a3432"    # coat tile and preview background
GREEN = "#21b455"        # preview background when green screen is on
NAV_HOVER = "#fdf8f3"    # #ffffff at 60 % over SIDE, flattened
WHITE = "#ffffff"

# ------------------------------------------------------------------ app vocabulary shown in the UI
# Must match catart.COATS / catart.DESKS / config.SIZES (tests/test_ui_widgets.py checks the keys).
COATS = {"pepper": "Black · green eyes", "gold": "Black · gold eyes", "calico": "Calico",
         "greywhite": "Grey and white", "silver": "Silver shaded", "mochi": "Mochi", "luna": "Luna",
         "tortie": "Tortie"}
DESKS = {   # name: (case, key, accent) from catart.DESKS
    "classic": ((30, 30, 30), (250, 247, 240), (242, 166, 90)),
    "mint": ((170, 222, 200), (250, 250, 246), (82, 170, 130)),
    "navy": ((44, 60, 110), (250, 247, 240), (242, 166, 90)),
    "pink": ((244, 196, 208), (255, 250, 250), (224, 112, 150)),
}
SIZES = {"Mini": 0.13, "Small": 0.18, "Normal": 0.24, "Big": 0.35}     # display order Mini..Big
NAP_MIN, NAP_MAX, NAP_STEP = 15, 300, 15

# ------------------------------------------------------------------ window metrics (logical px)
WIN_W, WIN_H = 770, 564
TITLE_H = 44
SIDEBAR_W = 178


def rgb(c):
    """'#rrggbb' or (r, g, b[, a]) -> (r, g, b, a)."""
    if isinstance(c, str):
        c = c.lstrip("#")
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), 255)
    return tuple(c) + (255,) if len(c) == 3 else tuple(c)


def mix(a, b, t):
    """Linear blend of two colours, t in [0, 1]."""
    a, b = rgb(a), rgb(b)
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def fmt_seconds(v):
    """Nap value pill text, as in the mockup: '45 s', '1 min', '1 min 30 s'."""
    v = int(v)
    if v < 60:
        return f"{v} s"
    m, s = divmod(v, 60)
    return f"{m} min" + (f" {s} s" if s else "")


def asset_path(*parts):
    """Bundled asset (frozen exe: under sys._MEIPASS; source: next to this module or via paths)."""
    rel = os.path.join("assets", *parts)
    p = resource_path(rel)
    return p if os.path.exists(p) else os.path.join(APP_DIR, rel)


_FONT_FILES = {600: "nunito-600.woff2", 700: "nunito-700.woff2", 800: "nunito-800.woff2"}
_FALLBACK = {600: "seguisb.ttf", 700: "segoeuib.ttf", 800: "segoeuib.ttf"}
_font_cache = {}
font_problems = []                      # filled when a bundled font is missing (shown nowhere, for tests/logs)


def _font_path(weight):
    name = _FONT_FILES[weight]
    for p in (resource_path(os.path.join("assets", "fonts", name)), os.path.join(APP_DIR, "assets", "fonts", name)):
        if os.path.exists(p):
            return p
    font_problems.append(f"missing {name}")
    return os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", _FALLBACK[weight])


def font(weight, px):
    """Nunito at ``weight`` (600/700/800) and ``px`` physical pixels (em size), cached."""
    weight = min(_FONT_FILES, key=lambda w: abs(w - weight))
    key = (weight, int(px))
    f = _font_cache.get(key)
    if f is None:
        try:
            f = ImageFont.truetype(_font_path(weight), max(1, int(px)))
        except OSError:
            font_problems.append(f"unreadable font {weight}")
            f = ImageFont.load_default(max(1, int(px)))
        _font_cache[key] = f
    return f


class Theme:
    """Scale-bound helper: ``S`` converts logical px, ``font`` returns scaled Nunito."""

    def __init__(self, scale=1.0):
        self.scale = float(scale)

    def S(self, v):
        return int(round(v * self.scale))

    def font(self, weight, size):
        return font(weight, round(size * self.scale))

    def text_width(self, text, weight, size):
        return self.font(weight, size).getlength(text) / self.scale        # logical px

    def wrap(self, text, weight, size, width):
        """Greedy word wrap to ``width`` logical px; returns a list of lines."""
        f, lines, cur = self.font(weight, size), [], ""
        limit = width * self.scale
        for word in text.split():
            trial = f"{cur} {word}".strip()
            if cur and f.getlength(trial) > limit:
                lines.append(cur)
                cur = word
            else:
                cur = trial
            while f.getlength(cur) > limit and len(cur) > 1:      # one long token (a path): break it
                cut = len(cur) - 1
                while cut > 1 and f.getlength(cur[:cut]) > limit:
                    cut -= 1
                sep = max(cur.rfind("\\", 0, cut), cur.rfind("/", 0, cut))
                cut = sep + 1 if sep > 0 else cut                  # prefer breaking after a separator
                lines.append(cur[:cut])
                cur = cur[cut:]
        if cur:
            lines.append(cur)
        return lines

    def icon(self, name, size, color):
        """Hugeicon ``name`` at ``size`` logical px, tinted ``color`` (RGBA, straight alpha)."""
        px = self.S(size)
        if uiicons is None:
            return Image.new("RGBA", (px, px), rgb(color)[:3] + (0,))
        return uiicons.icon(name, px, rgb(color)[:3])


# ------------------------------------------------------------------ primitives (physical px)
def canvas(w, h, bg):
    return Image.new("RGBA", (max(1, int(w)), max(1, int(h))), rgb(bg))


def shape_layer(w, h):
    """A transparent supersampled layer and its drawer; finish with ``down(layer)``."""
    im = Image.new("RGBA", (max(1, int(w)) * SS, max(1, int(h)) * SS), (0, 0, 0, 0))
    return im, ImageDraw.Draw(im)


def down(layer):
    return layer.reduce(SS)


_corner_cache = {}


def _corner_masks(r):
    """Four anti-aliased quarter-circle masks (tl, tr, br, bl) of radius r px, cached."""
    m = _corner_cache.get(r)
    if m is None:
        big = Image.new("L", (2 * r * SS, 2 * r * SS), 0)
        ImageDraw.Draw(big).ellipse((0, 0, 2 * r * SS - 1, 2 * r * SS - 1), fill=255)
        c = big.reduce(SS)
        m = (c.crop((0, 0, r, r)), c.crop((r, 0, 2 * r, r)), c.crop((r, r, 2 * r, 2 * r)), c.crop((0, r, r, 2 * r)))
        _corner_cache[r] = m
    return m


def _rrect_fill(img, box, r, fill):
    """Fast path for filled rounded rects: solid body, supersampled corners only (big panels in ~1 ms)."""
    x0, y0, x1, y1 = (int(round(v)) for v in box)
    w, h = x1 - x0, y1 - y0
    r = int(round(max(0, min(r, w / 2, h / 2))))
    col = rgb(fill)
    mask = Image.new("L", (w, h), col[3])
    if r > 0:
        tl, tr, br, bl = _corner_masks(r)
        if col[3] != 255:
            tl, tr, br, bl = (q.point(lambda v, a=col[3]: v * a // 255) for q in (tl, tr, br, bl))
        mask.paste(tl, (0, 0))
        mask.paste(tr, (w - r, 0))
        mask.paste(br, (w - r, h - r))
        mask.paste(bl, (0, h - r))
    layer = Image.new("RGBA", (w, h), col[:3] + (255,))
    layer.putalpha(mask)
    img.alpha_composite(layer, (x0, y0)) if x0 >= 0 and y0 >= 0 else _composite_clipped(img, layer, x0, y0)


def _composite_clipped(img, layer, x, y):
    cx, cy = max(0, -x), max(0, -y)
    if cx < layer.width and cy < layer.height:
        img.alpha_composite(layer.crop((cx, cy, layer.width, layer.height)), (x + cx, y + cy))


def rrect(img, box, r, fill=None, outline=None, width=0):
    """Anti-aliased rounded rectangle composited onto ``img``. box = (x0, y0, x1, y1) physical px."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        return
    if outline is None and fill is not None and w >= 2 and h >= 2:
        _rrect_fill(img, box, r, fill)
        return
    pad = 1
    lay, d = shape_layer(w + 2 * pad, h + 2 * pad)
    b = (pad * SS, pad * SS, (pad + w) * SS - 1, (pad + h) * SS - 1)
    rr = max(0, min(r, w / 2, h / 2)) * SS
    if fill is not None:
        d.rounded_rectangle(b, rr, fill=rgb(fill))
    if outline is not None and width > 0:
        d.rounded_rectangle(b, rr, outline=rgb(outline), width=int(round(width * SS)))
    img.alpha_composite(down(lay), (int(x0) - pad, int(y0) - pad))


def ring(img, box, r, color, width, gap=0):
    """Focus / selection ring ``gap`` px outside ``box``."""
    x0, y0, x1, y1 = box
    rrect(img, (x0 - gap - width, y0 - gap - width, x1 + gap + width, y1 + gap + width),
          r + gap + width, outline=color, width=width)


def circle(img, cx, cy, radius, fill):
    rrect(img, (cx - radius, cy - radius, cx + radius, cy + radius), radius, fill=fill)


def shadow(img, box, r, color, alpha, blur, dy=0):
    """Soft drop shadow (CSS box-shadow 0 dy blur color@alpha) composited onto ``img``."""
    x0, y0, x1, y1 = box
    m = int(blur * 2) + 2
    w, h = int(x1 - x0) + 2 * m, int(y1 - y0) + 2 * m
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((m, m, w - m - 1, h - m - 1), max(0, r), fill=int(255 * alpha))
    if blur > 0:
        mask = mask.filter(ImageFilter.GaussianBlur(blur / 2))
    col = Image.new("RGBA", (w, h), rgb(color)[:3] + (255,))
    col.putalpha(mask)
    img.alpha_composite(col, (int(x0) - m, int(y0 + dy) - m))


def text(img, xy, s, fnt, fill, anchor="ls"):
    ImageDraw.Draw(img).text((round(xy[0]), round(xy[1])), s, font=fnt, fill=rgb(fill), anchor=anchor)


def paste_icon(img, icon, x, y):
    img.alpha_composite(icon, (int(x), int(y)))


def stroke(img, pts, color, width):
    """Anti-aliased polyline with round joins (window-button glyphs, check marks)."""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    pad = int(width) + 2
    x0, y0 = int(min(xs)) - pad, int(min(ys)) - pad
    lay, d = shape_layer(max(xs) - x0 + pad + 1, max(ys) - y0 + pad + 1)
    sp = [((x - x0) * SS, (y - y0) * SS) for x, y in pts]
    w = max(1, int(round(width * SS)))
    d.line(sp, fill=rgb(color), width=w, joint="curve")
    for x, y in (sp[0], sp[-1]):
        d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=rgb(color))
    img.alpha_composite(down(lay), (x0, y0))


def contain(im, w, h):
    """Scale ``im`` to fit inside w x h (LANCZOS), keeping aspect."""
    if im.width <= 0 or im.height <= 0:
        return im
    f = min(w / im.width, h / im.height)
    size = (max(1, round(im.width * f)), max(1, round(im.height * f)))
    return im.resize(size, Image.LANCZOS) if size != im.size else im
