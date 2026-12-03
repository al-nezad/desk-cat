"""Approved clipping fixes: the third "z" stays inside the window; the running mouse sprite is not cut off.
Also: the pure render core and the DeskCat facade give identical pixels; the rim lookup keeps COATS pristine."""
import math
import os
import sys
import tempfile
import unittest
from collections import OrderedDict
from types import SimpleNamespace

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
from deskcat import render as rendering  # noqa: E402
from deskcat.config import SIZES  # noqa: E402
from deskcat.geometry import CRIT, CRIT_SCALE, SS  # noqa: E402
from deskcat.mouse_art import draw_mouse_running, draw_mouse_sitting, render_mouse  # noqa: E402

BASE = dict(coat="pepper", desk="classic", eyes="closed", look=None, head=(0, 20), lp=0.0, rp=0.0, pops=[], zs=[],
            hearts=[], click=None, wag=0.0)
PHASES = [i * 0.0315 for i in range(200)]          # > one full leg cycle (2 pi) in small steps


def same(a, b):
    return a.size == b.size and all(hi == 0 for lo, hi in ImageChops.difference(a, b).getextrema())


def side(k):
    return max(8, int(CRIT * (k * CRIT_SCALE)))


class _PadCtx(rendering.CritCtx):
    """CritCtx with P px of margin on every side (same supersample grid)."""
    P = 6

    def T(self, x, y):
        return ((x * self.k + self.P) * SS, (y * self.k + self.P) * SS)


class ZTests(unittest.TestCase):
    def test_top_z_never_reaches_row_0(self):
        for size, k in SIZES.items():
            cache = OrderedDict()
            for i in range(3):
                for n in range(0, 101, 2):
                    with self.subTest(size=size, z=i, age=n / 100):
                        im = rendering.render_cat(dict(BASE, zs=[(n / 100, i)]), k, False, cache)
                        top = im.getchannel("A").crop((0, 0, im.size[0], 1)).getextrema()[1]
                        self.assertEqual(top, 0)


class MouseSpriteTests(unittest.TestCase):
    def test_running_sprite_is_not_clipped(self):
        for size, k in SIZES.items():
            kc, s = k * CRIT_SCALE, side(k)
            P = _PadCtx.P
            for ph in PHASES:
                with self.subTest(size=size, ph=ph):
                    big = Image.new("RGBA", ((s + 2 * P) * SS, (s + 2 * P) * SS), (0, 0, 0, 0))
                    draw_mouse_running(_PadCtx(big, kc), ph)
                    big = big.reduce(SS)
                    a = big.getchannel("A")
                    inside = (P, P, P + s + 1, P + s)
                    self.assertEqual(a.getbbox() and _within(a.getbbox(), inside), True,
                                     f"art {a.getbbox()} leaves the sprite {inside}")
                    img, xoff = render_mouse("run", False, 0, 0, ph, 1, kc, s)
                    self.assertEqual((img.size, xoff), ((s + 1, s), 0))
                    self.assertTrue(same(img, big.crop(inside)))

    def test_mirrored_and_legacy_pixels(self):
        for size, k in SIZES.items():
            kc, s = k * CRIT_SCALE, side(k)
            for ph in PHASES[::20]:
                legacy = Image.new("RGBA", (s * SS, s * SS), (0, 0, 0, 0))     # the v1.0.2 s x s sprite
                draw_mouse_running(rendering.CritCtx(legacy, kc), ph)
                right = legacy.reduce(SS)
                left = legacy.transpose(Image.FLIP_LEFT_RIGHT).reduce(SS)
                img, xoff = render_mouse("run", False, 0, 0, ph, 1, kc, s)
                self.assertTrue(same(img.crop((0, 0, s, s)), right), (size, ph))
                img, xoff = render_mouse("run", False, 0, 0, ph, -1, kc, s)
                self.assertEqual(xoff, -1)
                self.assertTrue(same(img.crop((1, 0, s + 1, s)), left), (size, ph))
            for blink, sniff, ear in ((False, 0, 0), (True, 1, 2), (False, -2, 0)):
                legacy = Image.new("RGBA", (s * SS, s * SS), (0, 0, 0, 0))
                draw_mouse_sitting(rendering.CritCtx(legacy, kc), blink, sniff, ear)
                img, xoff = render_mouse("sit", blink, sniff, ear, 3.0, -1, kc, s)
                self.assertEqual(xoff, 0)
                self.assertTrue(same(img, legacy.reduce(SS)), "sitting sprite unchanged")


def _within(box, outer):
    return box[0] >= outer[0] and box[1] >= outer[1] and box[2] <= outer[2] and box[3] <= outer[3]


class CoreTests(unittest.TestCase):
    def test_facade_equals_pure_core(self):
        S = dict(BASE, coat="calico", eyes="open", look=(300, 1330), head=(3, -2), wag=5.0,
                 pops=[(0.1, "A", 0)], hearts=[(0.2, 480)])
        for size, k in SIZES.items():
            app = SimpleNamespace(k=k, cfg={"green": size == "Mini"}, cache=OrderedDict())
            a = rendering.render(app, S, 0.0)
            b = rendering.render_cat(S, k, size == "Mini", OrderedDict())
            self.assertTrue(same(a, b), size)
            self.assertEqual(a.size, rendering.win_size(k))

    def test_rim_lookup(self):
        for name, C in A.COATS.items():
            if not C["light"]:
                self.assertEqual(C["outline"], C["base"], f"{name}: COATS is not patched at import")
                self.assertEqual(A.rim(C), A.DARK_RIM)
            else:
                self.assertEqual(A.rim(C), C["outline"])


if __name__ == "__main__":
    unittest.main()
