"""deskcat.render.configure_allocator: Pillow arena settings are applied at import, never raise, and do not
change a single output byte."""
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

from PIL import Image  # noqa: E402

from deskcat import render as rendering  # noqa: E402
from deskcat import previews  # noqa: E402
from deskcat.config import COAT_NAMES, SIZES  # noqa: E402
from deskcat.mouse_art import render_mouse  # noqa: E402
from deskcat.geometry import CRIT_SCALE  # noqa: E402

CORE = Image.core


def frames():
    """A spread of cat frames (cold caches, effects, green) and mouse sprites as raw bytes."""
    out = []
    for size, k in SIZES.items():
        cache = OrderedDict()
        for coat in list(COAT_NAMES)[:4]:
            for S in (previews.rest_state(coat, "mint", k),
                      dict(previews.rest_state(coat, "navy", k), eyes="closed", head=(0, 20), zs=[(0.3, 0), (0.7, 2)],
                           pops=[(0.1, "A", 0)], hearts=[(0.4, 700)], lp=0.6)):
                out.append(rendering.render_cat(S, k, size == "Small", cache).tobytes())
        s = previews.mouse_side(k)
        for ph in (0.0, 1.9, 5.0):
            out.append(render_mouse("run", False, 0, 0, ph, -1, k * CRIT_SCALE, s)[0].tobytes())
    return out


class AllocatorTests(unittest.TestCase):
    def tearDown(self):
        rendering.configure_allocator()                          # leave the process as the app runs it

    def test_applied_at_import(self):
        self.assertEqual(CORE.get_block_size(), rendering.ARENA_BLOCK_SIZE)
        self.assertEqual(CORE.get_blocks_max(), rendering.ARENA_BLOCKS_MAX)
        self.assertTrue(rendering.configure_allocator())

    def test_output_identical(self):
        tuned = frames()
        CORE.set_blocks_max(0)                                   # Pillow defaults
        CORE.set_block_size(16 * 1024 * 1024)
        plain = frames()
        self.assertEqual(len(tuned), len(plain))
        self.assertTrue(all(a == b for a, b in zip(tuned, plain)))
        self.assertTrue(rendering.configure_allocator())
        self.assertEqual(frames(), tuned)

    def test_never_raises(self):
        self.assertFalse(rendering.configure_allocator(block_size=1000))     # not a multiple of 4096
        self.assertFalse(rendering.configure_allocator(blocks_max=-1))
        saved = Image.core
        try:
            Image.core = object()                                # a Pillow without the arena API
            self.assertFalse(rendering.configure_allocator())
        finally:
            Image.core = saved


if __name__ == "__main__":
    unittest.main()
