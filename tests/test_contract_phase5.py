"""Regression tests for the QA Phase 5 findings (reviews/qa-phase5.md), headless.

P6  renderer sleeps while the session is locked or the display is off (app.on_system_event)
F2  tray-less "Hide cat" is a timed (1 hour) hide, never an indefinite one
F6  a second launch beside an instance without a host window explains itself (no silent exit)
F7  letters are switched off at the input source while paused or hidden, and restored afterwards
Windows are never shown: win32.show_window is replaced by a recorder.
"""
import contextlib
import importlib.util
import json
import os
import time
import unittest
from importlib.machinery import SourceFileLoader

from tests import helpers
import deskcat.win32 as win32  # noqa: E402
from deskcat.app import DeskCat  # noqa: E402


def needs(*names):
    missing = [n for n in names if not hasattr(DeskCat, n)]
    return unittest.skipIf(missing, f"DeskCat lacks {missing}")


class _User32NoShow:
    """win32.user32 with ShowWindow recorded instead of called (trees older than win32.show_window)."""

    def __init__(self, real, calls):
        self._real, self._calls = real, calls

    def ShowWindow(self, hwnd, cmd):
        self._calls.append(cmd != 0)
        return 1

    def __getattr__(self, name):
        return getattr(self._real, name)


@contextlib.contextmanager
def no_show_window():
    calls, saved_fn, saved_u32 = [], getattr(win32, "show_window", None), win32.user32
    win32.show_window = lambda hwnd, show: calls.append(bool(show)) or True
    win32.user32 = _User32NoShow(saved_u32, calls)
    try:
        yield calls
    finally:
        win32.user32 = saved_u32
        if saved_fn is None:
            del win32.show_window
        else:
            win32.show_window = saved_fn


class FakeTray:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):                          # set_icon, refresh_tip, pump, stop, ...
        return lambda *a, **k: self.calls.append(name)


def saved():
    return json.loads(helpers.read_settings() or "{}")


class Base(unittest.TestCase):
    def setUp(self):
        self._stack = contextlib.ExitStack()
        self.addCleanup(self._stack.close)
        self.shows = self._stack.enter_context(no_show_window())
        self.err = self._stack.enter_context(helpers.capture_stderr())
        self.app = self._stack.enter_context(helpers.headless_app(settings={"schema": 2, "first_run": False}))


# ------------------------------------------------------------------ P6
@needs("on_system_event")
class DarkScreen(Base):
    def nap(self):
        app = self.app
        if not hasattr(app, "_dark"):
            self.skipTest("no lock/display-off handling (before P6)")
        now = time.perf_counter()
        app.last_input = now - app.cfg["nap_after"] - 10           # asleep: z's + head bob animate
        self.assertTrue(app.animating(now), "precondition: a napping cat animates")
        return now

    def pushes(self):
        return len(self.app.win.show.calls) + len(self.app.critter.win.show.calls)

    def assert_dark(self, now):
        app, n = self.app, self.pushes()
        self.assertFalse(app.animating(now))
        self.assertFalse(app.draw_frame(now))
        self.assertEqual(self.pushes(), n, "pixels pushed while nobody can see them")

    def assert_lit(self, now):
        app = self.app
        self.assertIsNone(app.last_sig, "no full repaint requested on resume")
        self.assertIsNone(app.critter.sig)
        self.assertTrue(app.animating(now))
        n = self.pushes()
        self.assertTrue(app.draw_frame(now))
        self.assertGreater(self.pushes(), n)

    def test_lock_then_unlock(self):
        now = self.nap()
        self.app.draw_frame(now)                                   # last_sig set
        self.app.on_system_event("lock", 0, 0)
        self.assert_dark(now + 0.1)
        self.app.on_system_event("unlock", 0, 0)
        self.assert_lit(now + 0.2)

    def test_display_off_then_on(self):
        now = self.nap()
        self.app.draw_frame(now)
        self.app.on_system_event("display_off", 0, 0)
        self.assert_dark(now + 0.1)
        self.app.on_system_event("display_on", 0, 0)
        self.assert_lit(now + 0.2)

    def test_mixed_order_stays_dark_until_both_cleared(self):
        now = self.nap()
        self.app.draw_frame(now)
        for kind in ("lock", "display_off", "unlock"):
            self.app.on_system_event(kind, 0, 0)
        self.assert_dark(now + 0.1)                                # display still off
        self.app.on_system_event("display_on", 0, 0)
        self.assert_lit(now + 0.2)

    def test_repeated_and_unmatched_events_are_harmless(self):
        now = self.nap()
        for kind in ("unlock", "display_on", "lock", "lock", "unlock"):
            self.app.on_system_event(kind, 0, 0)
        self.assertTrue(self.app.animating(now))

    def test_renderer_goes_to_sleep_while_dark(self):
        app = self.app
        with helpers.TimerGuard() as timer:
            now = self.nap()
            app.set_active(True)                                   # awake and napping at 60 fps
            app.next_frame = now
            app.on_system_event("lock", 0, 0)
            app.root.after = lambda ms, fn=None, *a: "after#qa"
            try:
                for _ in range(8):
                    app.last_input = time.perf_counter() - app.cfg["nap_after"] - 10
                    app.next_frame = time.perf_counter() - 0.001    # every tick is a frame deadline
                    app.tick()
            finally:
                del app.root.after
            self.assertFalse(app.active, "renderer (and 1 ms timer) still awake on a locked screen")
            self.assertEqual(timer.depth, 0, "".join(timer.calls))


# ------------------------------------------------------------------ F2
@needs("hide_for", "is_hidden")
class TraylessHide(Base):
    def test_hide_without_tray_is_one_hour(self):
        app = self.app
        self.assertIsNone(app.tray)
        before = time.time()
        app.hide_for(None)
        self.assertTrue(app.is_hidden())
        self.assertLess(abs(app.hidden_until - (before + 3600)), 5, app.hidden_until)
        self.assertLess(abs(saved()["hidden_until"] - (before + 3600)), 5, "timed hide not persisted")
        self.assertIn(False, self.shows)

    def test_hide_with_tray_stays_indefinite_and_unsaved(self):
        app = self.app
        app.tray = FakeTray()
        try:
            app.hide_for(None)
            self.assertTrue(app.is_hidden())
            self.assertEqual(app.hidden_until, float("inf"))
            self.assertIsNone(saved()["hidden_until"])
        finally:
            app.tray = None

    def test_explicit_hour_unchanged_without_tray(self):
        before = time.time()
        self.app.hide_for(120)
        self.assertLess(abs(self.app.hidden_until - (before + 120)), 5)


# ------------------------------------------------------------------ F7
@needs("set_paused", "hide_for", "unhide")
class LabelsAtSource(Base):
    def labels(self):
        return self.app.input.labels_enabled

    def test_paused_turns_labels_off_and_back(self):
        app = self.app
        self.assertTrue(self.labels())
        app.set_paused(True)
        self.assertFalse(self.labels())
        app.set_paused(False)
        self.assertTrue(self.labels())

    def test_hidden_turns_labels_off_and_back(self):
        app = self.app
        app.hide_for(60)
        self.assertFalse(self.labels())
        app.unhide()
        self.assertTrue(self.labels())
        self.assertEqual(self.shows[-2:], [True, True], "unhide did not re-show both windows")

    def test_letters_setting_still_wins(self):
        app = self.app
        app.set_settings(letters=False)
        app.set_paused(True)
        app.set_paused(False)
        self.assertFalse(self.labels(), "unpause re-enabled labels although letters are off")
        app.set_paused(True)
        app.set_settings(letters=True)
        self.assertFalse(self.labels(), "letters on while paused leaked labels")
        app.set_paused(False)
        self.assertTrue(self.labels())

    def test_timed_hide_expiry_restores_labels(self):
        app = self.app
        app.hide_for(1)
        self.assertFalse(self.labels())
        app.hidden_until = time.time() - 1                         # deadline passed
        app._last_hide_check = -1e9
        app.poll(time.perf_counter())
        self.assertFalse(app.is_hidden())
        self.assertTrue(self.labels())


# ------------------------------------------------------------------ F6
class SecondLaunchMessage(unittest.TestCase):
    def load_entry(self):
        path = os.path.join(helpers.REPO, "desk_cat.pyw")
        loader = SourceFileLoader("dc_phase5_test", path)
        spec = importlib.util.spec_from_file_location("dc_phase5_test", path, loader=loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod

    def run_main(self, signal_ok):
        dc = self.load_entry()
        boxes = []

        class U32:
            def MessageBoxW(self, *a):
                boxes.append(a)
                return 1

        dc.acquire_single_instance = lambda *a: False
        dc.signal_running_instance = lambda *a: signal_ok
        dc.user32 = U32()
        dc.DeskCat = lambda: self.fail("a second instance must not build the app")
        dc.main()
        return boxes

    def test_old_instance_without_host_window_gets_a_message(self):
        boxes = self.run_main(signal_ok=False)
        self.assertEqual(len(boxes), 1)
        self.assertIn("already running", boxes[0][1])

    def test_signalled_instance_needs_no_message(self):
        self.assertEqual(self.run_main(signal_ok=True), [])


if __name__ == "__main__":
    unittest.main()
