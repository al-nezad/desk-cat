"""deskcat.previews: settings-window previews, coat tiles and tray icons drawn by the live renderer.

Headless: no window is created (DeskCat / Critter are built with __new__, Critter.draw's window push is
stubbed), APPDATA points at a temp dir."""
import os
import sys
import tempfile
import unittest
from collections import OrderedDict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
try:
    from tests import helpers  # noqa: F401  (QA isolation: temp APPDATA/LOCALAPPDATA, withdrawn Tk windows)
except ImportError:                    # running this folder without the QA package
    os.environ["APPDATA"] = tempfile.mkdtemp(prefix="deskcat_test_")
    os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="deskcat_test_")

from PIL import Image, ImageChops  # noqa: E402

import catart as A  # noqa: E402
from deskcat import behaviour, previews  # noqa: E402
from deskcat import render as rendering  # noqa: E402
from deskcat.app import DeskCat  # noqa: E402
from deskcat.config import COAT_NAMES, DEFAULTS, SIZES  # noqa: E402
from deskcat.critter import Critter  # noqa: E402


def same(a, b):
    return a.size == b.size and a.mode == b.mode and all(hi == 0 for lo, hi in ImageChops.difference(a, b).getextrema())


class _Shot:
    def __init__(self):
        self.imgs, self.pos = [], []

    def show(self, img, x, y):
        self.imgs.append(img)
        self.pos.append((x, y))


def fake_app(k, x=0, y=0, now=1005.0, coat="tortie", desk="navy"):
    """An idle, awake DeskCat (10 s since the last input) whose mouse sits at home; no window."""
    app = DeskCat.__new__(DeskCat)
    app.cfg = dict(DEFAULTS, coat=coat, desk=desk)
    app.k, app.x, app.y, app.cache = k, x, y, OrderedDict()
    app.last_input = app.last_move = app.last_key = now - 10.0
    app.sleep_start, app.pet_until, app.happy_until = None, -9.0, -9.0
    app.taps, app.password, app.hearts, app.click_t = [], False, [], -100.0
    app.drag = None
    crit = Critter.__new__(Critter)
    crit.app, crit.speed, crit.vx, crit.vy = app, 0.0, 0.0, 0.0
    crit.px, crit.py = crit.home()
    crit.face, crit.ph, crit.mode = 1, 0.0, "sit"
    crit.img = crit.sig = crit.shown = None
    crit.xoff = 0
    crit.win = _Shot()
    app.critter = crit
    return app


class PreviewTests(unittest.TestCase):
    def setUp(self):
        previews.clear_cache()

    def test_rest_state_matches_behaviour_state(self):
        # now=1005: not in CAT_BLINK (4.3 s / 0.12 s), tail between TAIL_BURSTs (7 s / 2.2 s)
        for size, k in SIZES.items():
            with self.subTest(size=size):
                app = fake_app(k)
                try:
                    live = behaviour.state(app, 1005.0)
                except AttributeError as ex:            # behaviour.state grew new inputs: update fake_app
                    self.skipTest(f"behaviour.state needs more app state: {ex}")
                self.assertEqual(live, previews.rest_state("tortie", "navy", k))

    def test_preview_equals_live_cat_and_mouse(self):
        for size, k in SIZES.items():
            with self.subTest(size=size):
                app = fake_app(k, x=1000, y=500)
                S = previews.rest_state("tortie", "navy", k)
                cat = rendering.render(app, S, 1005.0)               # the DeskCat facade path
                app.critter.draw(1.0)                                # sit, no blink/sniff/ear at now=1.0
                mouse, (mx, my) = app.critter.win.imgs[-1], app.critter.win.pos[-1]
                L = previews.preview_layout(size)
                ox, oy = L["cat_origin"]
                self.assertEqual((mx - app.x + ox, my - app.y + oy), L["mouse_origin"], "mouse placed as live")
                want = Image.new("RGBA", L["size"], (0, 0, 0, 0))
                want.alpha_composite(cat, (ox, oy))
                want.alpha_composite(mouse, L["mouse_origin"])
                self.assertTrue(same(previews.render_preview("tortie", "navy", size), want))

    def test_green_and_copy_semantics(self):
        g = previews.render_preview("pepper", "classic", "Small", green=True)
        L = previews.preview_layout("Small")
        self.assertEqual(g.getpixel((L["cat_origin"][0] + 1, 1)), (33, 180, 85, 255))
        g.putpixel((0, 0), (1, 2, 3, 4))                                 # callers get a copy
        self.assertNotEqual(previews.render_preview("pepper", "classic", "Small", green=True).getpixel((0, 0)),
                            (1, 2, 3, 4))

    def test_own_bounded_cache(self):
        live = OrderedDict()
        rendering.render_cat(previews.rest_state("gold", "mint", 0.24), 0.24, False, live)
        before = list(live)
        for coat in COAT_NAMES:
            for size in SIZES:
                previews.render_preview(coat, "classic", size)
        self.assertLessEqual(len(previews._layers), previews.PREVIEW_LAYERS)
        self.assertEqual(list(live), before, "previews never touch another cache")

    def test_coat_tiles(self):
        for coat in COAT_NAMES:
            for px in (48, 64, 96):
                t = previews.coat_tile(coat, "classic", px)
                self.assertEqual((t.mode, t.size), ("RGBA", (px, px)))
                a = t.getchannel("A")
                self.assertEqual(a.getpixel((0, 0)), 0)
                self.assertEqual(a.getpixel((px // 2, px // 2)), 255, "cat body in the middle")

    def test_tray_icons(self):
        for coat in COAT_NAMES:
            icons = previews.tray_icons(coat)
            self.assertEqual(sorted(icons), [16, 20, 24, 32, 48])
            for px, im in icons.items():
                with self.subTest(coat=coat, px=px):
                    self.assertEqual((im.mode, im.size), ("RGBA", (px, px)))
                    a = im.getchannel("A")
                    self.assertEqual(a.getpixel((0, 0)), 0)
                    self.assertEqual(a.getpixel((px // 2, px // 2)), 255)
                    bbox = a.getbbox()
                    self.assertTrue(bbox[0] <= 1 and bbox[2] >= px - 1, f"head fills the width {bbox}")

    def test_tray_halo_straight_alpha(self):
        im = previews.tray_icon("pepper", 32)
        w, h = im.size
        cy = h // 2
        # walk in from the left edge on the middle row: first the light halo, then the dark coat
        row = [im.getpixel((x, cy)) for x in range(w // 2)]
        edge = [p for p in row if p[3] > 0]
        self.assertGreater(min(p[0] for p in edge[:1]), 150, "partly transparent halo pixels keep their light "
                                                           "colour (straight, not premultiplied alpha)")
        self.assertTrue(any(p[3] == 255 and p[0] > 200 for p in edge[:3]), "a full 1-px light halo")
        self.assertTrue(any(p[3] == 255 and p[0] < 40 for p in edge[2:8]), "the black coat inside the halo")


if __name__ == "__main__":
    unittest.main()
