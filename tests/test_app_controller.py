"""DeskCat as contracts.AppController, headless, WITHOUT start() (no tray, timer thread or raw input).

Written against the lead's wiring (lead/wiring:deskcat/app.py). Each test skips while the controller method it
needs is not on DeskCat yet, so the file is harmless on branches without the wiring.
Settings go to the isolated temp APPDATA; the settings window is built and "shown" under helpers.unmapped(),
so nothing is ever mapped or focused.
"""
import json
import time
import unittest

from PIL import Image

from tests import helpers
import deskcat.config as config  # noqa: E402
import deskcat.win32 as win32  # noqa: E402
from deskcat.app import DeskCat  # noqa: E402

try:
    from deskcat import ui_settings  # noqa: E402
except ImportError:                                   # pragma: no cover (UI not merged)
    ui_settings = None


def needs(*methods):
    missing = [m for m in methods if not callable(getattr(DeskCat, m, None))]
    return unittest.skipIf(missing, f"DeskCat lacks {missing} (lead/wiring not merged yet)")


def saved():
    return json.loads(helpers.read_settings() or "{}")


class ControllerCase(unittest.TestCase):
    def setUp(self):
        self._ctx = helpers.headless_app(settings=None)
        self.app = self._ctx.__enter__()
        self.addCleanup(self._ctx.__exit__, None, None, None)
        w = self.app.win_size()
        L, T, R, B = win32.work_area()
        self.app.x, self.app.y = (L + R) // 2 - w[0] // 2, (T + B) // 2 - w[1] // 2   # centred: no clamping


@needs("settings", "set_settings", "subscribe")
class SetSettings(ControllerCase):
    def test_each_setting_applies_saves_and_notifies(self):
        app, seen = self.app, []
        app.subscribe(seen.append)
        cases = [("coat", "luna"), ("desk", "mint"), ("letters", False), ("green", True), ("nap_after", 90),
                 ("size", "Big"), ("letters", True), ("green", False)]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                n = len(seen)
                app.set_settings(**{key: value})
                self.assertEqual(app.settings()[key], value)
                if key == "nap_after" and callable(getattr(app, "_save_now", None)):
                    self.assertNotEqual(saved().get(key), value, "nap_after must be debounced, not saved at once")
                    app._save_now()                       # flush the pending debounced save (I-1)
                self.assertEqual(saved()[key], value, "not saved to settings.json")
                self.assertEqual(len(seen), n + 1, "subscriber not notified exactly once")
                self.assertEqual(seen[-1][key], value)
                self.assertIsNone(app.last_sig, "no redraw requested")
        self.assertEqual(app.k, config.SIZES["Big"])
        if hasattr(app, "input"):
            self.assertTrue(app.input.labels_enabled)

    def test_nap_slider_saves_are_debounced(self):
        app = self.app
        if not callable(getattr(app, "_save_soon", None)):
            self.skipTest("no debounced save (before I-1)")
        before = saved().get("nap_after")
        jobs = []
        real_after = app.root.after
        app.root.after = lambda ms, fn=None, *a: jobs.append((ms, fn)) or real_after(ms, fn, *a) if fn else real_after(ms)
        try:
            for v in (60, 75, 90, 120):                   # a slider drag
                app.set_settings(nap_after=v)
        finally:
            del app.root.after
        self.assertEqual(saved().get("nap_after"), before, "a slider drag saved before it settled")
        self.assertEqual(len(jobs), 4)
        self.assertTrue(all(ms >= 300 for ms, _ in jobs), jobs)
        self.assertIsNotNone(app._save_job)
        app._save_now()
        self.assertEqual(saved()["nap_after"], 120)
        self.assertIsNone(app._save_job)

    def test_other_keys_still_save_immediately_and_include_pending_nap(self):
        app = self.app
        if not callable(getattr(app, "_save_soon", None)):
            self.skipTest("no debounced save (before I-1)")
        app.set_settings(nap_after=200)
        app.set_settings(coat="gold")                     # immediate full save also carries the nap value
        self.assertEqual((saved()["coat"], saved()["nap_after"]), ("gold", 200))

    def test_quit_flushes_pending_nap(self):
        app = self.app
        if not callable(getattr(app, "_save_soon", None)):
            self.skipTest("no debounced save (before I-1)")
        app.set_settings(nap_after=150)
        with helpers.capture_stderr():
            app.quit()
        self.assertEqual(saved()["nap_after"], 150)

    def test_letters_off_disables_labels_at_the_source(self):
        if not hasattr(self.app, "input"):
            self.skipTest("no app.input (input source not wired)")
        self.app.set_settings(letters=False)
        self.assertFalse(self.app.input.labels_enabled)

    def test_size_change_keeps_desk_anchored(self):
        app = self.app
        w, h = app.win_size()
        cx, by = app.x + w / 2, app.y + h
        for size in ("Big", "Mini", "Small", "Normal"):
            app.set_settings(size=size)
            w, h = app.win_size()
            self.assertEqual(app.k, config.SIZES[size])
            self.assertLessEqual(abs(app.x + w / 2 - cx), 1, size)
            self.assertLessEqual(abs(app.y + h - by), 1, size)

    def test_invalid_values_are_rejected_not_applied(self):
        app = self.app
        before = app.settings()
        with helpers.capture_stderr():
            app.set_settings(coat="black", size=["Big"], nap_after="soon")
        after = app.settings()
        for key in ("coat", "size", "nap_after"):
            self.assertIn(after[key], (before[key], config.DEFAULTS[key]), key)
        self.assertIn(after["coat"], config.COAT_NAMES)

    def test_unsubscribe_and_broken_subscriber(self):
        app, a, b = self.app, [], []
        unsub = app.subscribe(a.append)
        app.subscribe(lambda snap: 1 / 0)                 # a broken subscriber must not break the others
        app.subscribe(b.append)
        with helpers.capture_stderr():
            app.set_settings(coat="gold")
            self.assertEqual((len(a), len(b)), (1, 1))
            self.assertTrue(callable(unsub), "subscribe() must return an unsubscribe callable")
            unsub()
            unsub()                                       # idempotent
            app.set_settings(coat="tortie")
        self.assertEqual((len(a), len(b)), (1, 2))

    def test_snapshot_is_a_copy(self):
        snap = self.app.settings()
        snap["coat"] = "not-a-coat"
        self.assertNotEqual(self.app.settings()["coat"], "not-a-coat")


@needs("reset_position")
class ResetPosition(ControllerCase):
    def test_moves_to_bottom_right_of_its_monitor_and_saves(self):
        app = self.app
        app.reset_position()
        w, h = app.win_size()
        L, T, R, B = (win32.work_area_for_point(app.x + w // 2, app.y + h // 2)
                      if hasattr(win32, "work_area_for_point") else win32.work_area())
        self.assertEqual((app.x, app.y), (R - w - 20, B - h))
        self.assertEqual((saved()["x"], saved()["y"]), (app.x, app.y))


@needs("preview")
class Preview(ControllerCase):
    def test_preview_with_and_without_mouse(self):
        app = self.app
        with_mouse = app.preview("calico", "mint", "Normal", mouse=True)
        tile = app.preview("calico", "mint", "Normal", mouse=False)
        for img in (with_mouse, tile):
            self.assertIsInstance(img, Image.Image)
            self.assertEqual(img.mode, "RGBA")
            self.assertGreater(img.width * img.height, 0)
            self.assertIsNotNone(img.getbbox(), "blank preview")
        self.assertNotEqual(with_mouse.tobytes(), tile.tobytes())

    def test_preview_never_touches_the_live_cache(self):
        app = self.app
        before = list(app.cache)
        app.preview("luna", "pink", "Big", mouse=True)
        self.assertEqual(list(app.cache), before)


@needs("open_settings")
@unittest.skipIf(ui_settings is None, "ui_settings not merged")
class OpenSettings(ControllerCase):
    def test_one_window_reused_and_never_mapped(self):
        app = self.app
        with helpers.unmapped() as calls, helpers.capture_stderr():
            app.open_settings()
            first = app.settings_win
            self.assertIsInstance(first, ui_settings.SettingsWindow)
            self.assertTrue(first.alive)
            app.open_settings()
            self.assertIs(app.settings_win, first, "second open_settings() built a new window")
            self.assertEqual(helpers.visible_windows(), [])
            self.assertTrue(any(n in ("deiconify", "wm_deiconify") for n, _ in calls), "show() not reached")
            app.set_settings(coat="gold")                     # the open window is a subscriber: must not raise
            first.close()
        self.assertIsNone(app.settings_win, "on_close did not clear app.settings_win")
        with helpers.unmapped(), helpers.capture_stderr():
            app.open_settings()
            self.assertIsNot(app.settings_win, first)
            app.settings_win.close()


@needs("quit")
class Quit(unittest.TestCase):
    def test_quit_without_start_saves_balances_timer_and_closes(self):
        with helpers.TimerGuard() as timer, helpers.capture_stderr() as err:
            app = helpers.make_app(settings=None)
            try:
                app.set_active(True)
                if callable(getattr(app, "stop", None)):
                    app.stop()                                # idempotent even though start() never ran
                    app.set_active(True)
                app.x, app.y = app.x - 7, app.y - 3
                app.quit()
            finally:
                helpers.close_app(app)
        self.assertEqual(timer.depth, 0, "".join(timer.calls))
        self.assertEqual((saved()["x"], saved()["y"]), (int(app.x), int(app.y)))
        with self.assertRaises(Exception):
            app.root.winfo_exists()
        self.assertNotIn("Traceback", err.getvalue())


@needs("set_paused", "is_paused")
class Pause(ControllerCase):
    def test_pause_round_trip_persists_and_notifies(self):
        app, seen = self.app, []
        app.subscribe(seen.append)
        app.set_paused(True)
        self.assertTrue(app.is_paused())
        self.assertIs(saved()["paused"], True)
        app.set_paused(False)
        self.assertFalse(app.is_paused())
        self.assertIs(saved()["paused"], False)
        self.assertGreaterEqual(len(seen), 2)


if __name__ == "__main__":
    unittest.main()
