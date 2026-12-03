"""Cat pictures for the settings window and the tray, drawn by the live cat's own renderer.

    render_preview(coat, desk, size_name, *, green=False) -> Image   cat + sitting mouse, as on screen
    preview_layout(size_name) -> dict                                where the cat window sits in it
    coat_tile(coat, desk, px) -> Image                               px x px picker tile
    tray_icon(coat, px) -> Image                                     px x px head icon, 1-px light halo
    tray_icons(coat, sizes=TRAY_SIZES) -> {px: Image}
    clear_cache()

All images are RGBA with straight (non-premultiplied) alpha. For a Win32 HICON pass
img.tobytes("raw", "BGRA"): icons want straight alpha (only UpdateLayeredWindow wants premultiplied).
Nothing here touches a window, Tk or the live cat's state. The previews keep their own layer cache
(PREVIEW_LAYERS entries), so they never evict the live cat's cached layers. Not thread-safe: call from
the Tk thread, like the live renderer.
"""
import math
from collections import OrderedDict

from PIL import Image, ImageDraw

import catart as A

from .config import SIZES
from .geometry import CRIT, CRIT_SCALE, X0, Y0
from .mouse_art import render_mouse
from .render import WinCtx, body_layer, render_cat, win_size

PREVIEW_LAYERS = 48            # body/keyboard layers cached for previews (the live cat keeps its own 96)
RESULT_CACHE = 64              # finished preview / tile / icon images
TRAY_SIZES = (16, 20, 24, 32, 48)
HALO = (236, 236, 236)         # 1-px light rim so dark coats read on a dark taskbar (tray only, not cat art)
ICON_SS = 4                    # supersample for tray icons
HEAD_W = 311.0                 # head width in reel units incl. the 3.5-unit outline (418..722 + 2 x 3.5)
HEAD_CY = 880.0                # vertical centre of ear tips..chin incl. outline (about 743..1017)
TILE_BOX = (205, 735, 935, 1465)   # reel units: whole cat, tail and keyboard (730 x 730)

_layers = OrderedDict()
_results = OrderedDict()


def clear_cache():
    _layers.clear()
    _results.clear()


def _memo(key, make):
    hit = _results.get(key)
    if hit is None:
        hit = make()
        _results[key] = hit
        while len(_results) > RESULT_CACHE:
            _results.popitem(last=False)
    else:
        _results.move_to_end(key)
    return hit.copy()                                    # callers may draw on their copy


def _check(coat=None, desk=None, size_name=None):
    if coat is not None and coat not in A.COATS:
        raise KeyError(f"unknown coat {coat!r}")
    if desk is not None and desk not in A.DESKS:
        raise KeyError(f"unknown desk {desk!r}")
    if size_name is not None and size_name not in SIZES:
        raise KeyError(f"unknown size {size_name!r}")


def mouse_side(k):
    """Critter.side() for size factor k (same float order: CRIT * kc)."""
    return max(8, int(CRIT * (k * CRIT_SCALE)))


def rest_state(coat, desk, k):
    """Frame state of an idle, awake cat (not blinking, tail between bursts) watching its mouse sit at home.
    COPY of what behaviour.state() returns in that situation (deskcat/behaviour.py, state(): look =
    to_reel(critter.center()), head from look, eyes "open", wag 0.0); keep the two in step. The float order
    matches the live code for a cat window at (0, 0); tests/test_render_previews.py checks equality."""
    s = mouse_side(k)
    look = (X0 + ((205 - X0) * k) / k, Y0 + ((1440 - Y0) * k - s * 0.45) / k)
    head = (max(-12, min(12, (look[0] - 570) * 0.03)), max(-6, min(8, (look[1] - 900) * 0.015)))
    return dict(coat=coat, desk=desk, head=head, look=look, eyes="open", lp=0.0, rp=0.0, pops=[], zs=[],
                hearts=[], click=None, wag=0.0)


def preview_layout(size_name):
    """Geometry of render_preview(size_name): {'size', 'cat_origin', 'cat_size', 'mouse_origin', 'mouse_size'}.
    cat_origin is where the live cat window's top-left lies in the preview. The mouse uses Critter.home()
    and Critter.draw()'s position rule; floor() equals the live int() whenever the cat window's x is at
    least ~20 px (any normal position)."""
    _check(size_name=size_name)
    k = SIZES[size_name]
    w, h = win_size(k)
    s = mouse_side(k)
    mx = math.floor((205 - X0) * k - s / 2)
    my = math.floor((1440 - Y0) * k - s * 172 / 180)
    pad = max(0, -mx)
    return dict(size=(max(w + pad, mx + pad + s), max(h, my + s)), cat_origin=(pad, 0), cat_size=(w, h),
                mouse_origin=(mx + pad, my), mouse_size=(s, s))


def render_preview(coat, desk, size_name, *, green=False):
    """The cat window at `size_name` plus the little mouse sitting at home, exactly as the live app draws
    them at rest. Transparent background; with green=True the cat window area is green (as live)."""
    _check(coat, desk, size_name)

    def make():
        L = preview_layout(size_name)
        k = SIZES[size_name]
        cat = render_cat(rest_state(coat, desk, k), k, bool(green), _layers, PREVIEW_LAYERS)
        mouse, _ = render_mouse("sit", False, 0, 0, 0.0, 1, k * CRIT_SCALE, mouse_side(k))
        out = Image.new("RGBA", L["size"], (0, 0, 0, 0))
        out.alpha_composite(cat, L["cat_origin"])
        out.alpha_composite(mouse, L["mouse_origin"])
        return out
    return _memo(("preview", coat, desk, size_name, bool(green)), make)


def coat_tile(coat, desk, px):
    """px x px picker tile: the cat on its keyboard facing the viewer (pupils centred, head straight),
    drawn by the live renderer at k = px / 730."""
    _check(coat, desk)
    px = int(px)
    if px < 8:
        raise ValueError("px must be >= 8")

    def make():
        x0, y0, x1, y1 = TILE_BOX
        k = px / (x1 - x0)
        S = dict(coat=coat, desk=desk, head=(0, 0), look=None, eyes="open", lp=0.0, rp=0.0, pops=[], zs=[],
                 hearts=[], click=None, wag=0.0)
        cat = render_cat(S, k, False, _layers, PREVIEW_LAYERS)
        ox, oy = round((x0 - X0) * k), round((y0 - Y0) * k)
        out = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        out.alpha_composite(cat.crop((ox, oy, ox + px, oy + px)))
        return out
    return _memo(("tile", coat, desk, px), make)


class _IconCtx(WinCtx):
    """WinCtx framed on the cat's head: reel (570, HEAD_CY) at the centre of a px x px icon, ICON_SS supersample."""

    def __init__(self, img, k, px):
        super().__init__(img, k)
        self.px = px

    def T(self, x, y):
        return ((x - 570) * self.k * ICON_SS + self.px * ICON_SS / 2,
                (y - HEAD_CY) * self.k * ICON_SS + self.px * ICON_SS / 2)

    def R(self, r):
        return r * self.k * ICON_SS


def _head_shapes(c, d, fill, grow):
    # catart.silhouette() (skull, cheeks, ears) without the neck and body
    c.ell(570, 880, 140, 120, fill, grow, d)
    c.ell(570, 925, 152, 88, fill, grow, d)
    c.poly([(447, 872), (464, 752), (552, 800)], fill, grow + 5, d)
    c.poly([(588, 800), (676, 752), (693, 872)], fill, grow + 5, d)


def tray_icon(coat, px):
    """px x px head of `coat` (eyes open, pupils centred) with a 1-px light halo; straight alpha."""
    _check(coat)
    px = int(px)
    if px < 8:
        raise ValueError("px must be >= 8")

    def make():
        k = (px - 2) / HEAD_W                          # leaves exactly 1 px each side for the halo
        size = (px * ICON_SS, px * ICON_SS)
        C = A.COATS[coat]
        art = Image.new("RGBA", size, (0, 0, 0, 0))
        c = _IconCtx(art, k, px)
        body_layer(art, c, coat, 0, 0)                                    # the cat's own body layer, framed on the head
        for (ex, ey), col in zip((A.EYE_L, A.EYE_R), C["eyes"]):
            A.draw_eye(c, ex, ey, col, "open", None, C["light"])
        if C["nose"]:
            c.poly([(564, 950), (580, 950), (572, 960)], C["nose"], 2)       # as render_cat's nose
        keep = Image.new("L", size, 0)                                     # head only: drop neck, body, arms
        _head_shapes(c, ImageDraw.Draw(keep), 255, 3.5)
        art.putalpha(Image.composite(art.getchannel("A"), keep, keep))
        out = Image.new("RGBA", size, (0, 0, 0, 0))
        _head_shapes(_IconCtx(out, k, px), ImageDraw.Draw(out), HALO + (255,), 3.5 + 1.0 / k)
        out.alpha_composite(art)
        return out.convert("RGBa").reduce(ICON_SS).convert("RGBA")
    return _memo(("tray", coat, px), make)


def tray_icons(coat, sizes=TRAY_SIZES):
    return {int(n): tray_icon(coat, n) for n in sizes}
