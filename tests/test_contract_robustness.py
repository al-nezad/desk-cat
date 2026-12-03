"""Robustness contract (QA report 09: P1-P4; PHASE2_DECISIONS 12 + 13).

Tests decorated @unittest.expectedFailure document bugs in the current code. When Architecture
(config.py: validation, BOM, atomic save) or Animation (scheduler.py: throwing frame advances the
deadline) or the lead (app.py: save failures never break drag/quit) land a fix, the test reports
"unexpected success" and the run fails on purpose: then delete the decorator so it guards the fix.
Everything here is headless: temp APPDATA, withdrawn windows, winmm stubbed, no input injection.
"""
import json
import os
import time
import unittest

from tests import helpers
import catart  # noqa: E402
import deskcat.config as config  # noqa: E402


def valid_settings(cfg):
    """Every known key holds a usable value (decision 12: invalid values -> defaults per key)."""
    problems = []
    if cfg.get("coat") not in config.COAT_NAMES:
        problems.append(("coat", cfg.get("coat")))
    if not isinstance(cfg.get("size"), str) or cfg.get("size") not in config.SIZES:
        problems.append(("size", cfg.get("size")))
    if cfg.get("desk") not in catart.DESKS:
        problems.append(("desk", cfg.get("desk")))
    for key in ("letters", "green"):
        if not isinstance(cfg.get(key), bool):
            problems.append((key, cfg.get(key)))
    nap = cfg.get("nap_after")
    if isinstance(nap, bool) or not isinstance(nap, (int, float)) or not nap > 0:
        problems.append(("nap_after", nap))
    x, y = cfg.get("x"), cfg.get("y")
    if not ((x is None and y is None) or (all(isinstance(v, int) and not isinstance(v, bool) for v in (x, y)))):
        problems.append(("x,y", (x, y)))
    return problems


class SettingsLoad(unittest.TestCase):
    """config.load_cfg() on hostile settings files."""

    def setUp(self):
        helpers.write_settings(None)

    def tearDown(self):
        helpers.write_settings(None)

    def load(self, content):
        helpers.write_settings(content)
        return config.load_cfg()

    # --- already handled today (regression guards) ---
    def test_missing_file_gives_defaults(self):
        self.assertEqual(config.load_cfg(), config.DEFAULTS)

    def test_garbage_files_give_defaults(self):
        for content in ("", "[]", "null", "42", '{"coat": ', "\x00\x01", b"\xff\xfe\x00"):
            with self.subTest(content=content):
                self.assertEqual(valid_settings(self.load(content)), [])

    def test_valid_file_round_trips(self):
        cfg = dict(config.DEFAULTS, coat="luna", size="Big", desk="mint", letters=False, green=True, x=10, y=-20,
                   nap_after=90)
        config.save_cfg(cfg)
        self.assertEqual({k: v for k, v in config.load_cfg().items() if k in cfg}, cfg)

    def test_unknown_keys_preserved(self):
        self.assertEqual(self.load({"future_key": [1, 2]})["future_key"], [1, 2])

    # --- known bugs (P2): flip when config.py validates per key ---
    @unittest.expectedFailure
    def test_y_null_with_x_set(self):
        self.assertEqual(valid_settings(self.load({"x": 100, "y": None})), [])

    @unittest.expectedFailure
    def test_x_as_string(self):
        self.assertEqual(valid_settings(self.load({"x": "100", "y": 5})), [])

    @unittest.expectedFailure
    def test_size_unhashable(self):
        self.assertEqual(valid_settings(self.load({"size": ["Big"]})), [])

    @unittest.expectedFailure
    def test_unknown_coat(self):
        self.assertEqual(valid_settings(self.load({"coat": "black"})), [])

    @unittest.expectedFailure
    def test_unknown_desk(self):
        self.assertEqual(valid_settings(self.load({"desk": "wood"})), [])

    @unittest.expectedFailure
    def test_nap_after_string(self):
        self.assertEqual(valid_settings(self.load({"nap_after": "45"})), [])

    @unittest.expectedFailure
    def test_nap_after_not_positive(self):
        self.assertEqual(valid_settings(self.load({"nap_after": -5})), [])

    @unittest.expectedFailure
    def test_letters_not_bool(self):
        self.assertEqual(valid_settings(self.load({"letters": "maybe"})), [])

    @unittest.expectedFailure
    def test_bad_value_keeps_other_keys(self):
        cfg = self.load({"coat": "gold", "size": 7})
        self.assertEqual((cfg["coat"], cfg["size"]), ("gold", config.DEFAULTS["size"]))

    @unittest.expectedFailure
    def test_utf8_bom_is_tolerated(self):
        helpers.write_settings(b"\xef\xbb\xbf" + json.dumps({"coat": "gold", "x": 5, "y": 6}).encode())
        cfg = config.load_cfg()
        self.assertEqual((cfg["coat"], cfg["x"], cfg["y"]), ("gold", 5, 6))


class SettingsSave(unittest.TestCase):
    def setUp(self):
        helpers.write_settings(None)

    def tearDown(self):
        helpers.write_settings(None)

    @unittest.expectedFailure
    def test_interrupted_save_leaves_valid_json(self):
        """P3: a save that fails half-way must not leave a truncated settings.json (temp + os.replace)."""
        config.save_cfg(dict(config.DEFAULTS, coat="gold"))
        try:
            config.save_cfg(dict(config.DEFAULTS, coat="luna", x=object()))   # not JSON-serialisable
        except Exception:
            pass
        text = helpers.read_settings()
        try:
            data = json.loads(text)
        except ValueError:
            self.fail(f"settings.json corrupted by a failed save: {text!r}")
        self.assertIn(data.get("coat"), ("gold", "luna"))

    def test_save_creates_missing_dir(self):
        d = config.CFG_DIR
        if os.path.isdir(d):
            for n in os.listdir(d):
                os.remove(os.path.join(d, n))
            os.rmdir(d)
        config.save_cfg(dict(config.DEFAULTS))
        self.assertTrue(os.path.exists(helpers.settings_file()))


class StartupWithBadSettings(unittest.TestCase):
    """P2 end-to-end: DeskCat() must start and draw a frame whatever the settings file holds."""

    def tearDown(self):
        helpers.write_settings(None)

    def start_and_draw(self, settings):
        with helpers.headless_app(settings=settings) as app, helpers.capture_stderr():
            app.draw_frame(time.perf_counter())
            self.assertEqual(len(app.win.show.calls), 1, "no frame pushed")

    def test_defaults_start(self):
        self.start_and_draw(None)

    def test_garbage_file_starts(self):
        self.start_and_draw("{not json")

    @unittest.expectedFailure
    def test_y_null_starts(self):
        self.start_and_draw({"x": 100, "y": None})

    @unittest.expectedFailure
    def test_x_string_starts(self):
        self.start_and_draw({"x": "100", "y": 5})

    @unittest.expectedFailure
    def test_size_list_starts(self):
        self.start_and_draw({"size": ["Big"]})

    @unittest.expectedFailure
    def test_unknown_coat_draws(self):
        self.start_and_draw({"coat": "black"})

    @unittest.expectedFailure
    def test_unknown_desk_draws(self):
        self.start_and_draw({"desk": "wood"})

    @unittest.expectedFailure
    def test_nap_after_string_draws(self):
        self.start_and_draw({"nap_after": "45"})


class SaveFailures(unittest.TestCase):
    """P4: a settings save that fails (read-only file, AV, full disk) must not break drag or Quit."""

    def tearDown(self):
        helpers.write_settings(None)

    @unittest.expectedFailure
    def test_drag_release_with_failing_save_clears_drag(self):
        with helpers.headless_app(settings=None) as app, helpers.capture_stderr():
            app.drag = (10, 10, 0, 0, True)                 # a real drag (moved past the 4 px threshold)
            with helpers.broken_settings_dir():
                try:
                    app.on_release(None)
                finally:
                    stuck = app.drag
                    app.drag = None
            self.assertIsNone(stuck, "drag stays set: renderer never sleeps, mouse never chases again")

    @unittest.expectedFailure
    def test_quit_with_failing_save_still_quits(self):
        with helpers.headless_app(settings=None) as app, helpers.capture_stderr():
            app.set_active(True)
            with helpers.broken_settings_dir():
                try:
                    app.quit()
                except Exception:
                    pass
            self.assertFalse(app.active, "1 ms timer still held after Quit")
            self.assertFalse(_root_alive(app), "Quit did not close the app")

    def test_quit_balances_timer_and_saves(self):
        with helpers.TimerGuard() as timer:
            app = helpers.make_app(settings=None)
            try:
                app.set_active(True)
                app.quit()
            finally:
                helpers.close_app(app)
        self.assertEqual(timer.calls, ["B", "E"])
        self.assertFalse(_root_alive(app))
        self.assertIsNotNone(helpers.read_settings())


class FrameErrors(unittest.TestCase):
    """P1: a frame that throws must not turn the loop into a 1 ms spin (decision 13)."""

    def run_ticks(self, app, n=4):
        delays = []
        app.root.after = lambda ms, fn, *a: delays.append(ms) or "after#qa"
        try:
            for _ in range(n):
                app.last_input = self.last_tick = time.perf_counter()     # keep it animating
                app.tick()
        finally:
            del app.root.after
        return delays

    def test_healthy_frames_advance_deadline(self):
        with helpers.headless_app(settings=None) as app, helpers.capture_stderr() as err:
            self.run_ticks(app)
            self.assertGreater(app.next_frame, self.last_tick)
            self.assertEqual(err.getvalue(), "")

    @unittest.expectedFailure
    def test_throwing_frame_still_advances_deadline(self):
        with helpers.headless_app(settings=None) as app, helpers.capture_stderr():
            def boom(S, now):
                raise RuntimeError("render failed (test)")
            app.render = boom
            delays = self.run_ticks(app)
            self.assertGreater(app.next_frame, self.last_tick, "deadline not advanced after a failing frame")
            self.assertTrue(all(ms >= 5 for ms in delays), f"re-armed every {delays} ms (spin)")


def _root_alive(app):
    try:
        return bool(app.root.winfo_exists())
    except Exception:
        return False


if __name__ == "__main__":
    unittest.main()
