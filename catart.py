"""
Drawing primitives for Desk Cat: the cat's coats, desk colours, drawing context and the cat parts
(silhouette, eyes, paws, keycap pops, z's and hearts). Shapes are authored in the original reel's
1080x1920 coordinate space; desk_cat.pyw maps that space onto its window via WinCtx.

Trimmed from the promo-reel renderer (cat_reel.py): the reel-only scenes, titles, audio and
background code are gone, and with them the numpy dependency.
Needs: pillow
"""
import math

from PIL import ImageDraw, ImageFont

# Base Ctx maps reel space onto the reel's stage; desk_cat.pyw overrides T/R, these stay for Ctx itself.
SS = 2                                   # supersample for the stage layer

STAGE_Y0, STAGE_Y1 = 420, 1800           # area holding cat, desk and chips

PX, PY = 570, 1330                       # pivot for desk scaling

FONT_T = "C:/Windows/Fonts/seguibl.ttf"


# ------------------------------------------------------------------ coats

def coat(base, eyes, outline=None, detail=None, ear=None, patches=(), paw=None, tail=None,
         nose=None, light=False):
    return dict(base=base, eyes=eyes if isinstance(eyes, tuple) and isinstance(eyes[0], tuple) else (eyes, eyes),
                outline=outline or base, detail=detail or (58, 58, 58), ear=ear, patches=patches,
                paw=paw or base, tail=tail or base, nose=nose, light=light)


COATS = {
    "pepper": coat((20, 20, 20), (181, 214, 90)),
    "gold": coat((21, 21, 21), (240, 169, 43)),
    "calico": coat((251, 245, 234), (240, 169, 43), outline=(205, 196, 182), detail=(214, 204, 190),
                   ear=(240, 170, 170), nose=(214, 130, 130), light=True, tail=(226, 120, 44),
                   patches=[("h", 495, 860, 72, 62, (226, 120, 44)), ("h", 655, 835, 55, 48, (34, 30, 28)),
                            ("b", 700, 1110, 62, 95, (226, 120, 44)), ("b", 430, 1190, 52, 75, (34, 30, 28))]),
    "greywhite": coat((124, 130, 143), (240, 169, 43), outline=(98, 104, 116), detail=(98, 104, 116),
                      ear=(232, 170, 176), nose=(214, 130, 140), paw=(244, 244, 241), light=True,
                      patches=[("h", 570, 975, 72, 48, (244, 244, 241)), ("b", 570, 1130, 88, 140, (244, 244, 241))]),
    "silver": coat((218, 221, 226), (126, 196, 106), outline=(184, 189, 198), detail=(190, 195, 204),
                   ear=(238, 178, 184), nose=(214, 140, 150), light=True,
                   patches=[("h", 570, 800, 110, 50, (196, 200, 208))]),
    "mochi": coat((201, 180, 156), (79, 163, 224), outline=(170, 150, 127), detail=(172, 152, 130),
                  ear=(236, 168, 168), nose=(205, 120, 120), light=True),
    "luna": coat((160, 172, 190), ((79, 163, 224), (240, 180, 58)), outline=(128, 140, 160),
                 detail=(130, 142, 162), ear=(236, 172, 180), nose=(205, 125, 140), light=True,
                 patches=[("h", 640, 840, 46, 42, (236, 230, 218))]),
    "tortie": coat((42, 34, 32), (156, 203, 74), ear=(236, 168, 168),
                   patches=[("h", 505, 875, 78, 72, (217, 119, 43)), ("h", 652, 828, 52, 46, (239, 227, 204)),
                            ("b", 432, 1090, 40, 95, (217, 119, 43)), ("b", 700, 1120, 34, 85, (217, 119, 43))]),
}


DARK_RIM = (78, 78, 78)                  # soft grey rim for dark coats, so they stay visible on dark desktops


def rim(C):
    """Outline colour actually drawn around the body and tail: dark coats without their own outline get
    DARK_RIM. (Replaces the old import-time patch of COATS[...]["outline"]; COATS stays as authored.)"""
    return DARK_RIM if not C["light"] and C["outline"] == C["base"] else C["outline"]


DESKS = {
    "classic": dict(case=(30, 30, 30), key=(250, 247, 240), mod=(226, 220, 208), acc=(242, 166, 90),
                    mouse=(251, 247, 239), wheel=(242, 166, 90)),
    "mint": dict(case=(170, 222, 200), key=(250, 250, 246), mod=(205, 236, 222), acc=(82, 170, 130),
                 mouse=(214, 240, 228), wheel=(82, 170, 130)),
    "navy": dict(case=(44, 60, 110), key=(250, 247, 240), mod=(214, 220, 236), acc=(242, 166, 90),
                 mouse=(242, 196, 92), wheel=(44, 60, 110)),
    "pink": dict(case=(244, 196, 208), key=(255, 250, 250), mod=(250, 222, 230), acc=(224, 112, 150),
                 mouse=(255, 236, 242), wheel=(224, 112, 150)),
}


# ------------------------------------------------------------------ helpers
def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def smooth(x):
    x = clamp(x)
    return x * x * (3 - 2 * x)


def ease_out_back(x, k=1.7):
    x = clamp(x) - 1
    return 1 + (k + 1) * x ** 3 + k * x ** 2


# ------------------------------------------------------------------ drawing context
class Ctx:
    def __init__(self, img, scale):
        self.img = img
        self.d = ImageDraw.Draw(img)
        self.s = scale

    def T(self, x, y):
        return ((PX + (x - PX) * self.s) * SS, (PY + (y - PY) * self.s - STAGE_Y0) * SS)

    def R(self, r):
        return r * self.s * SS

    def ell(self, cx, cy, rx, ry, fill, grow=0, d=None, outline=None, width=0):
        d = d or self.d
        x0, y0 = self.T(cx - rx - grow, cy - ry - grow)
        x1, y1 = self.T(cx + rx + grow, cy + ry + grow)
        d.ellipse([x0, y0, x1, y1], fill=fill, outline=outline, width=int(self.R(width)) if width else 0)

    def poly(self, pts, fill, grow=0, d=None):
        d = d or self.d
        P = [self.T(*p) for p in pts]
        d.polygon(P, fill=fill)
        if grow:
            d.line(P + [P[0]], fill=fill, width=max(1, int(self.R(grow * 2))), joint="curve")

    def line(self, pts, fill, width, d=None, caps=True):
        d = d or self.d
        P = [self.T(*p) for p in pts]
        w = max(1, int(self.R(width)))
        d.line(P, fill=fill, width=w, joint="curve")
        if caps:
            for p in (P[0], P[-1]):
                d.ellipse([p[0] - w / 2, p[1] - w / 2, p[0] + w / 2, p[1] + w / 2], fill=fill)

    def rrect(self, x0, y0, x1, y1, r, fill, outline=None, width=0):
        a, b = self.T(x0, y0), self.T(x1, y1)
        self.d.rounded_rectangle([a[0], a[1], b[0], b[1]], radius=self.R(r), fill=fill, outline=outline,
                                 width=int(self.R(width)) if width else 0)


def bezier(p0, p1, p2, p3, n=24):
    out = []
    for i in range(n + 1):
        u = i / n
        a = (1 - u) ** 3
        b = 3 * (1 - u) ** 2 * u
        c = 3 * (1 - u) * u ** 2
        e = u ** 3
        out.append((a * p0[0] + b * p1[0] + c * p2[0] + e * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + e * p3[1]))
    return out


def font(path, size, _cache={}):
    k = (path, size)
    if k not in _cache:
        _cache[k] = ImageFont.truetype(path, size)
    return _cache[k]


# ------------------------------------------------------------------ cat
EYE_L, EYE_R = (518, 902), (628, 902)


def silhouette(c, d, fill, grow, hx, hy):
    c.ell(570 + hx, 880 + hy, 140, 120, fill, grow, d)                 # skull
    c.ell(570 + hx, 925 + hy, 152, 88, fill, grow, d)                  # cheeks
    c.poly([(447 + hx, 872 + hy), (464 + hx, 752 + hy), (552 + hx, 800 + hy)], fill, grow + 5, d)
    c.poly([(588 + hx, 800 + hy), (676 + hx, 752 + hy), (693 + hx, 872 + hy)], fill, grow + 5, d)
    c.ell(570, 1025, 108, 92, fill, grow, d)                           # neck / chest
    c.ell(568, 1165, 148, 190, fill, grow, d)                          # body


def draw_eye(c, ex, ey, col, mode, look, light):
    lid = (30, 30, 30) if light else tuple(int(v * 0.85) for v in col)
    if mode in ("open", "blink"):
        if mode == "blink":
            c.line([(ex - 36, ey + 2), (ex, ey + 8), (ex + 36, ey + 2)], lid, 6)
            return
        c.ell(ex, ey, 44, 40, (18, 18, 18) if light else (20, 20, 20))
        c.ell(ex, ey, 40, 36, col)
        dx, dy = 0.0, 0.0
        if look:
            vx, vy = look[0] - ex, look[1] - ey
            m = math.hypot(vx, vy) or 1
            k = min(1.0, m / 300)
            dx, dy = vx / m * 15 * k, vy / m * 11 * k
        c.ell(ex + dx, ey + dy, 14, 23, (14, 14, 14))
        c.ell(ex + dx - 6, ey + dy - 9, 5, 6, (255, 255, 255))
    elif mode == "slit":
        c.ell(ex, ey + 4, 40, 7, col)
        c.line([(ex - 40, ey + 1), (ex + 40, ey + 1)], lid, 4)
    elif mode == "happy":                                              # ^ ^
        c.line(bezier((ex - 34, ey + 10), (ex - 18, ey - 18), (ex + 18, ey - 18), (ex + 34, ey + 10)), lid, 7)
    elif mode == "closed":                                             # sleepy u
        c.line(bezier((ex - 34, ey), (ex - 18, ey + 20), (ex + 18, ey + 20), (ex + 34, ey)), lid, 7)


def draw_paws(c, S):
    C = COATS[S["coat"]]
    ring = C["outline"] if C["light"] else C["detail"]
    lp = (515, 1302 - 40 * S["lp"])
    rp = (625, 1302 - 40 * S["rp"])
    for x, y in (lp, rp):
        c.ell(x, y, 42, 27, ring)
        c.ell(x, y, 38, 24, C["paw"])
        if C["light"]:
            for k in (-14, 0, 14):
                c.line([(x + k, y + 10), (x + k, y + 20)], C["outline"], 3, caps=False)


def draw_keypops(c, S):
    for age, ch, paw in S["pops"]:
        x = (515 if paw == 0 else 625) + (-70 if paw == 0 else 70)
        y = 1255 - 60 * smooth(age / 0.75)
        a = 1 - smooth((age - 0.4) / 0.35)
        if a <= 0:
            continue
        g = int(255 * a)
        sz = 26 * (0.6 + 0.4 * ease_out_back(age / 0.2))
        c.rrect(x - sz, y - sz, x + sz, y + sz, 8, (255, 255, 255, g), (27, 27, 27, g), 3)
        f = font(FONT_T, int(c.R(30)))
        X, Y = c.T(x, y)
        c.d.text((X, Y), ch, font=f, fill=(27, 27, 27, g), anchor="mm")


def draw_extras(c, S):
    for age, i in S["zs"]:
        a = int(255 * (1 - smooth((age - 0.6) / 0.4)))
        f = font(FONT_T, int(c.R(30 + 14 * i)))
        X, Y = c.T(690 + 30 * i + 20 * math.sin(age * 4), 840 - 110 * age - 40 * i)   # 840: top z stays inside the window
        c.d.text((X, Y), "z", font=f, fill=(27, 27, 27, a), anchor="mm")
    for age, hx in S["hearts"]:
        a = int(255 * (1 - smooth((age - 0.5) / 0.5)))
        x, y = hx + 12 * math.sin(age * 6), 820 - 140 * age
        r = 13
        col = (238, 96, 120, a)
        c.ell(x - r * 0.55, y, r * 0.65, r * 0.65, col)
        c.ell(x + r * 0.55, y, r * 0.65, r * 0.65, col)
        c.poly([(x - r * 1.15, y + 3), (x + r * 1.15, y + 3), (x, y + r * 1.5)], col)
