"""Golden frames: the live cat's pixels must not change unless the lead approves a visual change.

* Manifest (always, also on CI): 300 non-text frames exact against tests/helpers_golden_manifest.py.
  The 8 text frames (cat_fx_*, cat_green_*) depend on the system font: exact locally, warn-only when
  the CI env var is set (until one CI run proves they match; then set DESKCAT_GOLDEN_TEXT_STRICT=1).
* Reference dir (when C:\\PC\\desk_cat_dev\\reference_frames or DESKCAT_REFERENCE_FRAMES exists):
  every frame exact against the PNGs, and the manifest must agree with them.
Rendered frames go to a temp dir; it is kept (and printed) when anything differs, for
  python C:\\PC\\desk_cat_dev\\bench\\golden.py --compare <reference_frames> <that dir>
"""
import os
import shutil
import sys
import tempfile
import unittest

from PIL import Image

from tests import helpers
from tests import helpers_golden as G

FRAMES, ERRORS, HASHES, OUT = {}, {}, {}, None
_failed = []


def setUpModule():
    global OUT
    OUT = tempfile.mkdtemp(prefix="deskcat_golden_test_")
    with helpers.headless_app(settings=None) as app:
        frames, errors = G.render_golden(app)
    FRAMES.update(frames)
    ERRORS.update(errors)
    for name, img in frames.items():
        img.save(os.path.join(OUT, name))
        HASHES[name] = G.frame_hash(img)


def tearDownModule():
    if _failed:
        sys.stderr.write(f"\n[golden] frames kept for inspection: {OUT}\n"
                         f"  python {os.path.join(helpers.DEV_DIR, 'bench', 'golden.py')} --compare "
                         f"{G.reference_dir() or '<reference_frames>'} {OUT}\n")
    else:
        shutil.rmtree(OUT, ignore_errors=True)


def text_strict():
    return os.environ.get("DESKCAT_GOLDEN_TEXT_STRICT") == "1" or not os.environ.get("CI")


class GoldenManifest(unittest.TestCase):
    def setUp(self):
        self.manifest = G.load_manifest()

    def fail_kept(self, msg):
        _failed.append(self.id())
        self.fail(msg)

    def test_308_frames_rendered(self):
        self.assertEqual(len(self.manifest), 308)
        self.assertEqual(sorted(set(FRAMES) | set(ERRORS)), sorted(self.manifest))

    def test_non_text_frames_exact(self):
        bad = [(n, ERRORS.get(n, "pixels differ")) for n in sorted(self.manifest)
               if not G.is_text_frame(n) and HASHES.get(n) != self.manifest[n]]
        if bad:
            self.fail_kept(f"{len(bad)} of 300 non-text golden frames differ: {bad[:10]}")

    def test_text_frames(self):
        names = [n for n in sorted(self.manifest) if G.is_text_frame(n)]
        self.assertEqual(len(names), 8)
        bad = [(n, ERRORS.get(n, "pixels differ")) for n in names if HASHES.get(n) != self.manifest[n]]
        if bad and text_strict():
            self.fail_kept(f"text golden frames differ: {bad}")
        if bad:
            _failed.append(self.id())
            self.skipTest(f"WARN (CI, font-dependent) {len(bad)}/8 text frames differ: {[n for n, _ in bad]}")

    def test_render_is_deterministic_with_cold_cache(self):
        with helpers.headless_app(settings=None) as app:
            frames, errors = G.render_golden(app)
            app.cache.clear()
            again, _ = G.render_golden(app)
        for n in ("cat_coat_calico_Big.png", "cat_head_luna_3_Normal.png", "mouse_run_-1_3.3_Mini.png"):
            self.assertEqual(G.frame_hash(frames[n]), G.frame_hash(again[n]), n)
            self.assertEqual(G.frame_hash(frames[n]), HASHES[n], n)


@unittest.skipUnless(G.reference_dir(), "reference_frames not available (CI); manifest tests cover it")
class GoldenReferenceDir(unittest.TestCase):
    def test_exact_against_reference_frames(self):
        ref = G.reference_dir()
        names = sorted(n for n in os.listdir(ref) if n.endswith(".png"))
        self.assertEqual(names, sorted(set(FRAMES) | set(ERRORS)), "frame set differs from reference_frames")
        bad = []
        for n in names:
            with Image.open(os.path.join(ref, n)) as im:
                if G.frame_hash(im) != HASHES.get(n):
                    bad.append((n, ERRORS.get(n, "pixels differ")))
        if bad:
            _failed.append(self.id())
            self.fail(f"{len(bad)} of {len(names)} frames differ from {ref}: {bad[:10]}")

    def test_manifest_matches_reference_frames(self):
        ref, manifest = G.reference_dir(), G.load_manifest()
        stale = []
        for n in sorted(manifest):
            path = os.path.join(ref, n)
            if not os.path.exists(path):
                stale.append((n, "missing"))
                continue
            with Image.open(path) as im:
                if G.frame_hash(im) != manifest[n]:
                    stale.append((n, "hash"))
        self.assertFalse(stale, "tests/helpers_golden_manifest.py is stale; regenerate with "
                                "python -m tests.helpers_golden --write-manifest " + ref)


if __name__ == "__main__":
    unittest.main()
