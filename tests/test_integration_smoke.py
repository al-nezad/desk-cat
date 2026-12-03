"""Headless integration smoke test: the real app (make_app) driven for 4 s of simulated time.

A fake clock replaces deskcat.scheduler.time, a fake cursor replaces deskcat.scheduler.cursor_pos, and
root.after is captured so the test itself plays the Tk event loop (each tick at the delay it asked for).
Input is scripted (two letter keys, a cursor sweep, one click) through a fake Win32 facade:
  * Input merged (deskcat.input_poll.PollInputSource): app.poll -> PollInputSource(api=fake).drain()
    -> apply_events_legacy(app, events, now)
  * before that: the legacy deskcat.input_poll.poll with its Win32 names (user32, last_input_tick,
    password_focused) replaced by the fake.
Asserts: frames pushed at <= 60 fps, the mouse runs and comes home, labelled taps H and I, the click,
no 'frame error' on stderr, no visible window, 1 ms timer balanced. Skips if a seam it needs is missing.
"""
import ctypes
import ctypes.wintypes as wt
import os
import types
import unittest

from tests import helpers
import deskcat.input_poll as input_poll  # noqa: E402
import deskcat.scheduler as scheduler  # noqa: E402
from deskcat.timing import FRAME  # noqa: E402

DURATION = 4.0                                           # chase ends 1.4 s after the last move
KEYS = [(0.50, 0.56, 0x48), (0.70, 0.76, 0x49)]          # H, I (down, up, vk) in seconds from start
BUTTONS = [(1.20, 1.25, 0x01)]                           # left click while the cursor moves
MOVE = (0.9, 1.4)                                        # cursor sweeps during this interval


class FakeInput:
    """Scripted keyboard/mouse in the shape of input_poll's facade (and the legacy Win32 names)."""

    def __init__(self, clock, t0, origin):
        self.clock, self.t0, self.origin = clock, t0, origin
        self.pressed_since = {}                          # vk -> time of the last "bit 0" read

    def rel(self):
        return self.clock.t - self.t0

    def _down(self, vk, r):
        return any(a <= r < b and v == vk for a, b, v in KEYS + BUTTONS)

    def get_async_key_state(self, vk):
        r = self.rel()
        last = self.pressed_since.get(vk, -1.0)
        self.pressed_since[vk] = r
        recent = any(v == vk and last < a <= r for a, b, v in KEYS + BUTTONS)
        return (0x8000 if self._down(vk, r) else 0) | (0x0001 if recent else 0)

    def last_input_tick(self):
        r = self.rel()
        times = [t for a, b, v in KEYS + BUTTONS for t in (a, b) if t <= r]
        if r >= MOVE[0]:
            times.append(min(r, MOVE[1]))
        return int((self.t0 + max(times, default=-1.0)) * 1000) & 0xFFFFFFFF

    def cursor_pos(self):
        r = min(max(self.rel(), MOVE[0]), MOVE[1]) - MOVE[0]
        ox, oy = self.origin
        return int(ox - 400 + 500 * r), int(oy - 150 + 120 * r)

    def password_focused(self):
        return False


class FakeUser32:
    def __init__(self, fake):
        self.fake = fake

    def GetAsyncKeyState(self, vk):
        s = self.fake.get_async_key_state(vk)
        return s - 0x10000 if s & 0x8000 else s          # c_short semantics, like the real call


class Clock:
    def __init__(self, t):
        self.t = t

    def perf_counter(self):
        return self.t


def visible_windows_of_this_process():
    u = ctypes.windll.user32
    pid, found = os.getpid(), []
    CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(h, _):
        p = wt.DWORD()
        u.GetWindowThreadProcessId(ctypes.c_void_p(h), ctypes.byref(p))
        if p.value == pid and u.IsWindowVisible(ctypes.c_void_p(h)):
            found.append(h)
        return True
    u.EnumWindows(CB(cb), 0)
    return found


class IntegrationSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (hasattr(scheduler, "time") and hasattr(scheduler, "cursor_pos")):
            raise unittest.SkipTest("scheduler no longer exposes time/cursor_pos seams; update the smoke driver")
        cls.mode = "source" if hasattr(input_poll, "PollInputSource") else "legacy"
        if cls.mode == "legacy" and not all(hasattr(input_poll, n) for n in ("user32", "last_input_tick",
                                                                               "password_focused", "poll")):
            raise unittest.SkipTest("neither PollInputSource nor the legacy poll seams are available")
        cls.result = cls.run_scenario()

    @classmethod
    def run_scenario(cls):
        res = dict(cat=[], crit_modes=[], taps=[], wake=[], visible=None, stderr="", timer=None, ticks=0)
        saved = {}

        def patch(mod, name, value):
            saved.setdefault((mod, name), getattr(mod, name))
            setattr(mod, name, value)

        with helpers.TimerGuard() as timer, helpers.capture_stderr() as err:
            app = helpers.make_app(settings=None)
            try:
                t0 = helpers.now()
                clock = Clock(t0)
                fake = FakeInput(clock, t0, (app.x, app.y))
                patch(scheduler, "time", types.SimpleNamespace(perf_counter=clock.perf_counter))
                patch(scheduler, "cursor_pos", fake.cursor_pos)
                if cls.mode == "source":
                    src = input_poll.PollInputSource(api=fake)
                    src.start(lambda: None)

                    def poll(now):
                        input_poll.apply_events_legacy(app, src.drain(now, app.cursor), now)
                else:
                    patch(input_poll, "user32", FakeUser32(fake))
                    patch(input_poll, "last_input_tick", fake.last_input_tick)
                    patch(input_poll, "password_focused", fake.password_focused)
                    app.last_li, app.last_mouse = fake.last_input_tick(), fake.cursor_pos()
                    poll = (lambda real: lambda now: real(app, now))(input_poll.poll)

                def recorded_poll(now):
                    poll(now)
                    res["taps"].extend((round(now - t0, 3), label) for t, _, label in app.taps if t == now)
                app.poll = recorded_poll

                cat_show = app.win.show
                app.win.show = lambda img, x, y: (res["cat"].append(clock.t - t0), cat_show(img, x, y))
                pending = []
                app.root.after = lambda ms, fn, *a: pending.append(ms) or "after#smoke"
                while clock.t - t0 < DURATION:
                    pending.clear()
                    app.tick()
                    res["ticks"] += 1
                    res["crit_modes"].append(app.critter.mode)
                    if not pending:
                        raise AssertionError("tick() scheduled no follow-up via root.after")
                    res["wake"].append(pending[-1])
                    clock.t += pending[-1] / 1000.0
                res["click_rel"] = app.click_t - t0
                res["home"] = (app.critter.px, app.critter.py), app.critter.home()
                res["visible"] = visible_windows_of_this_process()
            finally:
                for (mod, name), value in saved.items():
                    setattr(mod, name, value)
                app.root.__dict__.pop("after", None)
                helpers.close_app(app)
        res["stderr"], res["timer"] = err.getvalue(), (timer.calls, timer.depth)
        return res

    def test_frames_pushed_at_most_60fps(self):
        cat = self.result["cat"]
        self.assertGreaterEqual(len(cat), 60, f"only {len(cat)} cat frames in {DURATION} s")
        self.assertLessEqual(len(cat), int(DURATION * 60) + 2)
        gaps = [b - a for a, b in zip(cat, cat[1:])]
        self.assertGreaterEqual(min(gaps), FRAME - 0.002, "frames pushed faster than 60 fps")

    def test_mouse_runs_and_comes_home(self):
        self.assertIn("run", self.result["crit_modes"])
        self.assertEqual(self.result["crit_modes"][-1], "sit")
        (px, py), (hx, hy) = self.result["home"]
        self.assertLess(abs(px - hx) + abs(py - hy), 6, "mouse did not return home within 1 s of the cursor stopping")

    def test_labelled_taps(self):
        labels = [label for _, label in self.result["taps"] if label]
        self.assertEqual(labels, ["H", "I"], self.result["taps"])
        for (t, label), want in zip([x for x in self.result["taps"] if x[1]], (0.50, 0.70)):
            self.assertLess(abs(t - want), 0.02, f"{label} registered {t - want:+.3f} s late")

    def test_click_registered(self):
        self.assertLess(abs(self.result["click_rel"] - BUTTONS[0][0]), 0.02)

    def test_no_frame_errors(self):
        self.assertNotIn("frame error", self.result["stderr"])
        self.assertEqual(self.result["stderr"].strip(), "")

    def test_timer_balanced(self):
        calls, depth = self.result["timer"]
        self.assertIn("B", calls, "renderer never woke")
        self.assertEqual(depth, 0, "".join(calls))

    def test_no_visible_window(self):
        self.assertEqual(self.result["visible"], [])

    def test_input_polled_about_120_hz_while_awake(self):
        awake = [ms for ms in self.result["wake"] if ms < 16]
        self.assertTrue(awake)
        self.assertLessEqual(max(awake), 17)


if __name__ == "__main__":
    unittest.main()
