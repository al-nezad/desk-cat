"""deskcat.uiicons: Pillow-only rasteriser for the bundled Hugeicons stroke icons."""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
try:
    from tests import helpers  # noqa: F401  (QA isolation: temp APPDATA/LOCALAPPDATA, withdrawn Tk windows)
except ImportError:                    # running this folder without the QA package
    os.environ["APPDATA"] = tempfile.mkdtemp(prefix="deskcat_test_")
    os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="deskcat_test_")

from deskcat import uiicons  # noqa: E402

SIZES = (16, 20, 21, 24, 32, 48)


class IconTests(unittest.TestCase):
    def test_every_icon_every_size(self):
        for name in uiicons.NAMES:
            for px in SIZES:
                with self.subTest(name=name, px=px):
                    im = uiicons.icon(name, px, (90, 70, 60))
                    self.assertEqual(im.mode, "RGBA")
                    self.assertEqual(im.size, (px, px))
                    r, g, b, a = im.split()
                    self.assertEqual((r.getextrema(), g.getextrema(), b.getextrema()),
                                     ((90, 90), (70, 70), (60, 60)), "straight alpha: colour is uniform")
                    lo, hi = a.getextrema()
                    self.assertEqual(lo, 0)
                    self.assertGreaterEqual(hi, 250, "strokes reach full coverage")
                    for corner in ((0, 0), (px - 1, 0), (0, px - 1), (px - 1, px - 1)):
                        self.assertLess(a.getpixel(corner), 40, "icons keep a margin")
                    coverage = sum(a.histogram()[i] * i for i in range(256)) / 255 / (px * px)
                    self.assertTrue(0.05 < coverage < 0.45, coverage)

    def test_aliases_and_colours(self):
        a = uiicons.icon("PawPrintIcon", 24, "#e8742c")
        b = uiicons.icon("paw", 24, (232, 116, 44))
        self.assertEqual(a.tobytes(), b.tobytes())
        half = uiicons.icon("cat", 24, (0, 0, 0, 128)).getchannel("A")
        full = uiicons.icon("cat", 24, (0, 0, 0)).getchannel("A")
        self.assertEqual(half.getextrema()[1], full.getextrema()[1] * 128 // 255)
        with self.assertRaises(KeyError):
            uiicons.icon("nope", 24, (0, 0, 0))
        with self.assertRaises(ValueError):
            uiicons.icon("cat", 0, (0, 0, 0))

    def test_stroke_scale_thickens(self):
        def cov(s):
            h = uiicons.icon("information-circle", 32, (0, 0, 0), stroke_scale=s).getchannel("A").histogram()
            return sum(i * n for i, n in enumerate(h))
        self.assertLess(cov(0.8), cov(1.0))
        self.assertLess(cov(1.0), cov(1.4))

    def test_icons_use_only_supported_commands(self):
        for name, els in uiicons.ICONS.items():
            for el in els:
                if el[0] == "path":
                    cmds = {t for t in uiicons._TOK.findall(el[1]) if t.isalpha()}
                    self.assertLessEqual(cmds, set("MLHVCZ"), name)

    def test_path_parser(self):
        # relative == absolute
        a = uiicons.path_polylines("M2 2L10 2L10 10Z")
        b = uiicons.path_polylines("m2 2l8 0l0 8z")
        self.assertEqual(a, b)
        self.assertTrue(a[0][1])
        # H/V and an implicit line-to after M
        (pts, closed), = uiicons.path_polylines("M1 1 5 1H9V4")
        self.assertEqual(pts, [(1.0, 1.0), (5.0, 1.0), (9.0, 1.0), (9.0, 4.0)])
        self.assertFalse(closed)
        # two half arcs make a circle of radius 8 around (12, 12)
        (pts, closed), = uiicons.path_polylines("M4 12A8 8 0 1 0 20 12A8 8 0 1 0 4 12Z")
        for x, y in pts:
            self.assertAlmostEqual(((x - 12) ** 2 + (y - 12) ** 2) ** 0.5, 8.0, delta=0.01)
        self.assertGreater(max(y for x, y in pts), 19.9)        # sweep 0 from (4,12) to (20,12) passes y=20
        self.assertLess(min(y for x, y in pts), 4.1)
        # quadratic + smooth quadratic, smooth cubic: endpoints land exactly
        (pts, _), = uiicons.path_polylines("M2 22Q5 18 8 22T14 22")
        self.assertEqual(pts[-1], (14.0, 22.0))
        self.assertLess(min(y for x, y in pts), 20.5)
        self.assertGreater(max(y for x, y in pts if x > 8.5), 23.5)  # T reflects the control point below
        (pts, _), = uiicons.path_polylines("M2 6C4 2 8 2 10 6S16 10 20 4")
        self.assertEqual(pts[-1], (20.0, 4.0))


if __name__ == "__main__":
    unittest.main()
