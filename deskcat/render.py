"""Cat rendering: drawing contexts, cached body/keyboard layers, the per-frame render and its signature.

Functions taking `self` receive the DeskCat app (moved verbatim from DeskCat methods)."""
from PIL import Image, ImageDraw

import catart as A

from .geometry import RW, RH, SS, X0, Y0  # noqa: F401  (RW/RH used via app.win_size)

# give dark coats a soft grey rim so they stay visible on dark desktops
for _c in A.COATS.values():
    if not _c["light"] and _c["outline"] == _c["base"]:
        _c["outline"] = (78, 78, 78)


class WinCtx(A.Ctx):
    def __init__(self, img, k):
        self.img = img
        self.d = ImageDraw.Draw(img)
        self.s = 1.0
        self.k = k

    def T(self, x, y):
        return ((x - X0) * self.k * SS, (y - Y0) * self.k * SS)

    def R(self, r):
        return r * self.k * SS

    def line(self, pts, fill, width, d=None, caps=True):
        # PIL's joint="curve" costs a pie-slice per vertex; round joints with plain dots instead
        d = d or self.d
        P = [self.T(*p) for p in pts]
        w = max(1, int(self.R(width)))
        d.line(P, fill=fill, width=w)
        r = w / 2
        dots = P if caps else P[1:-1]
        if w > 2:
            for x, y in dots:
                d.ellipse([x - r, y - r, x + r, y + r], fill=fill)


class CritCtx(WinCtx):
    def T(self, x, y):
        return (x * self.k * SS, y * self.k * SS)


def signature(self, S):
    r = lambda v: round(v, 2) if isinstance(v, float) else v
    look = None if S["look"] is None else (round(S["look"][0] / 4), round(S["look"][1] / 4))
    return (S["coat"], S["desk"], S["eyes"], look, tuple(map(r, S["head"])), r(S["lp"]), r(S["rp"]), len(S["pops"]), len(S["zs"]), len(S["hearts"]),
            S["click"] is not None, S["wag"], self.k, self.cfg["green"], self.x, self.y)

def cached(self, key, build, limit=96):
    hit = self.cache.get(key)
    if hit is not None:
        self.cache.move_to_end(key)
        return hit
    w, h = self.win_size()
    img = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
    build(img, WinCtx(img, self.k))
    box = img.getbbox() or (0, 0, 1, 1)
    hit = (img.crop(box), box[:2])
    self.cache[key] = hit
    while len(self.cache) > limit:
        self.cache.popitem(last=False)
    return hit

def build_body(self, img, c, coat_key, hx, hy):
    C = A.COATS[coat_key]
    if C["outline"] != C["base"]:
        A.silhouette(c, c.d, C["outline"], 3.5, hx, hy)
    mask = Image.new("L", img.size, 0)
    A.silhouette(c, ImageDraw.Draw(mask), 255, 0, hx, hy)
    layer = Image.new("RGB", img.size, C["base"])
    ld = ImageDraw.Draw(layer)
    for part, px, py, rx, ry, col in C["patches"]:
        ox, oy = (hx, hy) if part == "h" else (0, 0)
        c.ell(px + ox, py + oy, rx, ry, col, 0, ld)
    img.paste(layer, (0, 0), mask)
    if C["ear"]:
        c.poly([(470 + hx, 846 + hy), (474 + hx, 778 + hy), (528 + hx, 806 + hy)], C["ear"], 4)
        c.poly([(612 + hx, 806 + hy), (666 + hx, 778 + hy), (670 + hx, 846 + hy)], C["ear"], 4)
    det = C["detail"]
    c.line(A.bezier((500, 1075), (482, 1150), (498, 1230), (512, 1282)), det, 4)
    c.line(A.bezier((640, 1075), (658, 1150), (642, 1230), (628, 1282)), det, 4)

def build_keyboard(self, img, c, desk):
    D = A.DESKS[desk]
    c.rrect(276, 1308, 934, 1458, 20, D["case"])
    c.rrect(276, 1440, 934, 1458, 8, tuple(int(v * 0.75) for v in D["case"]))

    # The keyboard faces the cat, so from the viewer's side the key layout is rotated 180°:
    # the space bar sits at the top edge, under the cat's paws (as in the promo reel).
    def key(x0, y0, x1, y1, r, col):
        c.rrect(294 + 916 - x1, 1320 + 1438 - y1, 294 + 916 - x0, 1320 + 1438 - y0, r, col)

    for r, (y, n) in enumerate([(1320, 15), (1347, 15), (1374, 14), (1401, 14)]):
        kw = (916 - 294 - (n - 1) * 5) / n
        for k in range(n):
            kx = 294 + k * (kw + 5)
            col = D["key"]
            if k in (0, n - 1) or (r == 3 and k in (1, n - 2)):
                col = D["mod"]
            if (r, k) in ((0, 0), (2, 0), (3, n - 1)):
                col = D["acc"]
            key(kx, y, kx + kw, y + 22, 5, col)
    key(294, 1428, 380, 1438, 4, D["mod"])
    key(386, 1428, 820, 1438, 4, D["key"])
    key(826, 1428, 916, 1438, 4, D["mod"])

def render(self, S, now):
    w, h = self.win_size()
    img = Image.new("RGBA", (w * SS, h * SS), (40, 40, 40, 0))
    c = WinCtx(img, self.k)
    if self.cfg["green"]:
        img.paste((33, 180, 85, 255), (0, 0, img.size[0], img.size[1]))
    C = A.COATS[S["coat"]]
    hx, hy = round(S["head"][0]), round(S["head"][1])
    # tail (sways every frame, cheap)
    wag = S["wag"]
    tail = A.bezier((680, 1210), (800, 1230), (780, 1075 + wag * 0.3), (868, 1062 + wag), 16)
    if C["outline"] != C["base"]:
        c.line(tail, C["outline"], 38)
    c.line(tail, C["tail"], 32)
    # body + head silhouette with patches (cached per head offset)
    layer, pos = self.cached(("body", S["coat"], self.k, hx, hy),
                             lambda im, cc: self.build_body(im, cc, S["coat"], hx, hy))
    img.alpha_composite(layer, pos)
    # face
    for (ex, ey), col in zip((A.EYE_L, A.EYE_R), C["eyes"]):
        A.draw_eye(c, ex + hx, ey + hy, col, S["eyes"], S["look"], C["light"])
    if C["nose"]:
        c.poly([(564 + hx, 950 + hy), (580 + hx, 950 + hy), (572 + hx, 960 + hy)], C["nose"], 2)
    wcol = (120, 120, 120) if C["light"] else (190, 190, 190)
    for sgn, x0 in ((-1, 492), (1, 652)):
        for dy, ang in ((-6, -10), (4, 0), (14, 10)):
            c.line([(x0 + hx, 960 + dy + hy), (x0 + sgn * 46 + hx, 960 + dy + ang + hy)], wcol, 2, caps=False)
    # keyboard (cached)
    layer, pos = self.cached(("kb", S["desk"], self.k), lambda im, cc: self.build_keyboard(im, cc, S["desk"]))
    img.alpha_composite(layer, pos)
    A.draw_paws(c, S)
    if S["pops"] or S["zs"] or S["hearts"]:
        fx = Image.new("RGBA", img.size, (0, 0, 0, 0))
        fc = WinCtx(fx, self.k)
        A.draw_keypops(fc, S)
        A.draw_extras(fc, S)
        img.alpha_composite(fx)
    return img.reduce(SS)
