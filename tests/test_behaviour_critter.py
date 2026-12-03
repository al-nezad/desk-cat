"""Critter with the approved MOTION profile (no Win32): on screen, no overshoot or turn-back, no
sliding or pose flicker while sitting; sprite push with Graphics' xoff. LEGACY_MOTION parity is covered
by test_behaviour_traces."""
import math
import unittest

from deskcat import win32

from tests.test_behaviour_helpers import (DT, WORK, B, C, Ev, FakeWin, Host, Sim, one_monitor,
                                          two_monitors)


def mover(target_fn, secs_moving):
    """A cursor script: moves (2 px jitter) around target_fn(t) for secs_moving, then stands still."""
    st = {"t": 0.0}

    def each(sim):
        st["t"] += DT
        if st["t"] <= secs_moving:
            x, y = target_fn(st["t"])
            return (), (int(x) + (int(st["t"] * 500) % 2) * 2, int(y))
        return (), None
    return each


def sprite_rect(c):
    s = c.side()
    return (c.px - s / 2, c.py - s * (C.FEET / C.CRIT), c.px + s / 2, c.py)


class OnScreen(unittest.TestCase):
    def _chase(self, cursor, bounds=one_monitor, host_kw=None):
        h = Host(bounds=bounds, **(host_kw or {}))
        sim = Sim(h)
        worst = 0.0
        for _ in range(int(2.5 / DT)):
            sim.tick((), (cursor[0] + (sim.n % 2) * 2, cursor[1]))
            l, t, r, b = bounds(*cursor)
            x0, y0, x1, y1 = sprite_rect(h.critter)
            worst = max(worst, l - x0, t - y0, x1 - r, y1 - b)
        return h, worst

    def test_bottom_right_left_top_edges(self):
        for cur in ((600, 1075), (600, 1039), (1915, 500), (2, 500), (900, 0), (1919, 1079)):
            h, worst = self._chase(cur)
            self.assertLessEqual(worst, 0.5, f"cursor {cur}: sprite leaves the work area by {worst:.1f}px")

    def test_legacy_goes_off_screen(self):
        h = Host(motion=C.LEGACY_MOTION)
        sim = Sim(h)
        sim.run(2.0, lambda s: ((), (600 + (s.n % 2) * 2, 1075)))
        self.assertGreater(h.critter.py - h.critter.side() * 172 / 180, 1040)   # documents the v1.0.2 bug

    def test_other_monitor(self):
        h, _ = self._chase((-1500, 1075), bounds=two_monitors)     # arrives within 2.5 s (3263 px)
        x0, y0, x1, y1 = sprite_rect(h.critter)
        l, t, r, b = two_monitors(-1500, 1075)
        self.assertTrue(l <= x0 and x1 <= r and t <= y0 and y1 <= b, sprite_rect(h.critter))

    def test_home_clamped_when_cat_half_off_screen(self):
        for x, y in ((-97, 500), (800, 1013), (1823, 500)):
            h = Host(bounds=one_monitor, x=x, y=y)
            l, t, r, b = WORK
            x0, y0, x1, y1 = sprite_rect(h.critter)
            self.assertTrue(l <= x0 and x1 <= r and t <= y0 and y1 <= b, (x, y, sprite_rect(h.critter)))

    def test_home_unclamped_when_on_screen(self):
        h = Host(bounds=one_monitor)
        self.assertEqual(h.critter.home(), h.critter.raw_home())


def now_chasing(h, now):
    return h.critter.target(now)[0]


class NoOvershoot(unittest.TestCase):
    def _return_home(self, offset, motion):  # noqa: C901
        h = Host(bounds=None, motion=motion)
        sim = Sim(h)
        hx, hy = h.critter.home()
        tgt = (hx + offset[0], hy + offset[1])
        sim.run(3.0, mover(lambda t: tgt, 3.0))
        sx, sy = h.critter.px - hx, h.critter.py - hy
        n = math.hypot(sx, sy)
        ux, uy = sx / n, sy / n
        worst, turned_back, approaching = 0.0, False, False
        for _ in range(int(6 / DT)):
            sim.tick()
            c = h.critter
            along = (c.px - hx) * ux + (c.py - hy) * uy
            worst = max(worst, -along)
            d = math.hypot(c.px - hx, c.py - hy)
            closing = -(c.vx * (c.px - hx) + c.vy * (c.py - hy)) / d if d else 0.0   # px/s toward home
            if closing > 1.0 and c.mode == "run" and not now_chasing(h, sim.now):
                approaching = True
            if approaching and closing < -1.0:
                turned_back = True                                   # moving away from home again
        return worst, turned_back, (h.critter.px, h.critter.py) == (hx, hy)

    def test_no_overshoot_or_turn_back(self):
        for off in ((300, -300), (1500, -700), (-1500, -400), (60, 0), (-40, -10), (0, -500)):
            worst, turned_back, home = self._return_home(off, C.MOTION)
            self.assertLessEqual(worst, 0.5, f"offset {off}: overshoot {worst:.1f}px")
            self.assertFalse(turned_back, f"offset {off}: turned back near home")
            self.assertTrue(home, f"offset {off}: not settled at home")

    def test_legacy_overshoots(self):
        worst, turned_back, _ = self._return_home((1500, -700), C.LEGACY_MOTION)
        self.assertGreater(worst, 20)
        self.assertTrue(turned_back)

    def test_brake_stops_fast_arrival(self):
        """Mouse at full speed straight at a target 30 px away: the brake prevents passing it."""
        h = Host(bounds=None)
        c = h.critter
        hx, hy = c.home()
        c.px, c.py, c.vx, c.vy, c.speed, c.mode = hx + 30, hy, -1700.0, 0.0, 1700.0, "run"
        now = 1000.0
        for _ in range(240):
            now += DT
            c.update(now)
            self.assertGreaterEqual(c.px - hx, -0.5)


class NoSlidingWhileSitting(unittest.TestCase):
    def _check(self, h, sim, each, secs):
        c = h.critter
        prev = None
        for _ in range(int(secs / DT)):
            ev, cur = each(sim)
            hx, hy = c.home()
            before = (c.mode, c.px - hx, c.py - hy, c.px, c.py)
            sim.tick(ev, cur)
            hx, hy = c.home()
            if before[0] == "sit" and c.mode == "sit":
                moved_world = math.hypot(c.px - before[3], c.py - before[4])
                moved_rel = math.hypot(c.px - hx - before[1], c.py - hy - before[2])
                self.assertTrue(moved_world <= 1e-9 or moved_rel <= C.MOTION.snap_dist,
                                f"sitting mouse slid {moved_world:.2f}px")
            prev = before
        return prev

    def test_creeping_cursor(self):
        for speed in (5, 10, 20, 50):
            h = Host(bounds=one_monitor)
            sim = Sim(h)
            sim.run(2.0, mover(lambda t: (700, 500), 2.0))          # arrive and sit beside the pointer
            st = {"x": 700.0}

            def creep(s, v=speed):
                st["x"] += v * DT
                return (), (int(st["x"]), 500)
            self._check(h, sim, creep, 3.0)

    def test_return_home_and_drag_follow(self):
        h = Host(bounds=one_monitor)
        sim = Sim(h)
        sim.run(1.5, mover(lambda t: (400, 300), 1.5))
        self._check(h, sim, lambda s: ((), None), 4.0)
        h.on_press()
        for i in range(60):                                          # slow then fast drag
            h.cursor = (h.cursor[0] - (1 if i < 30 else 9), h.cursor[1])
            h.on_drag()
            sim.tick()
        h.on_release(sim.now)
        self._check(h, sim, lambda s: ((), None), 3.0)


class PoseStability(unittest.TestCase):
    def _switches(self, script, secs=4.0):
        h = Host(bounds=one_monitor)
        sim = Sim(h)
        sim.run(2.0, mover(lambda t: (700, 500), 2.0))
        n, prev = 0, h.critter.mode
        for i in range(int(secs / DT)):
            sim.tick((), script(i))
            if h.critter.mode != prev:
                n, prev = n + 1, h.critter.mode
        return n

    def test_creep_does_not_flicker(self):
        for v in (2, 5, 8, 20):
            n = self._switches(lambda i, v=v: (700 + int(v * i * DT), 500))
            self.assertLessEqual(n, 4, f"{v} px/s: {n} sit/run switches in 4 s")

    def test_small_nudges_keep_sitting(self):
        n = self._switches(lambda i: (700 + i // 60, 500) if i % 60 == 0 else None)   # +1 px every 0.5 s
        self.assertEqual(n, 0)


class Draw(unittest.TestCase):
    def test_push_only_on_change_and_xoff(self):
        h = Host(bounds=one_monitor)
        c = h.critter
        c.win = FakeWin()
        now = 1000.001                                       # outside the blink/sniff/ear windows
        self.assertTrue(c.draw(now))
        self.assertFalse(c.draw(now))                        # same pose, same place: nothing pushed
        s = c.side()
        self.assertEqual(c.win.pushed[-1][1:], (int(c.px - s / 2), int(c.py - s * 172 / 180)))
        c.mode, c.face, c.ph = "run", -1, 1.0
        self.assertTrue(c.draw(now))
        self.assertEqual(c.xoff, -1)
        self.assertEqual(c.win.pushed[-1][1], int(c.px - s / 2) - 1)   # mirrored run sprite: one column left
        self.assertEqual(c.win.pushed[-1][0].size, (s + 1, s))         # Graphics' 1-px wider running sprite
        h.click_t = now
        c.draw(now + 0.1)
        self.assertLess(c.win.pushed[-1][2], int(c.py - s * 172 / 180))  # hop lifts the sprite


class Misc(unittest.TestCase):
    def test_stall_no_teleport(self):
        h = Host(bounds=one_monitor)
        sim = Sim(h)
        sim.run(0.5, mover(lambda t: (300, 300), 0.5))
        x, y = h.critter.px, h.critter.py
        sim.now += 5.0                                                # Tk stalled 5 s
        sim.tick((), (300, 300))
        self.assertLessEqual(math.hypot(h.critter.px - x, h.critter.py - y), 1700 * 0.05 + 1e-6)

    def test_snap_home_and_hop(self):
        h = Host(bounds=one_monitor)
        c = h.critter
        c.px, c.py, c.vx, c.speed, c.mode = 10.0, 10.0, 300.0, 300.0, "run"
        c.snap_home(1001.0)
        self.assertEqual((c.px, c.py, c.speed, c.mode), (*c.home(), 0.0, "sit"))
        h.click_t = 1000.0
        self.assertEqual(c.hop(999.0), 0.0)
        self.assertAlmostEqual(c.hop(1000.175), c.side() * 0.2)
        self.assertEqual(c.hop(1000.35), 0.0)

    def test_settles_quiet(self):
        """After the chase the mouse comes to rest exactly (speed 0), so the renderer can sleep."""
        h = Host(bounds=one_monitor)
        sim = Sim(h)
        sim.run(1.0, mover(lambda t: (700, 400), 1.0))
        sim.run(5.0)
        self.assertEqual(h.critter.speed, 0.0)
        self.assertEqual((h.critter.px, h.critter.py), h.critter.home())

    def test_bounds_provider_is_injected(self):
        calls = []
        h = Host(bounds=lambda x, y: calls.append((x, y)) or WORK)
        sim = Sim(h)
        sim.run(0.2, mover(lambda t: (700, 400), 0.2))
        self.assertTrue(calls)

    def test_real_work_area_provider(self):
        """win32.work_area_for_point (read-only query) as the bounds provider: home lies in that area."""
        h = Host(bounds=win32.work_area_for_point)
        l, t, r, b = win32.work_area_for_point(*h.critter.raw_home())
        x0, y0, x1, y1 = sprite_rect(h.critter)
        self.assertTrue(l <= x0 and x1 <= r and t <= y0 and y1 <= b)

    def test_constructor_defaults(self):
        h = Host()
        c = C.Critter(h, win=FakeWin())                       # app.py today: Critter(self)
        self.assertEqual((c.mode, c.face, c.ph, c.xoff, c.sig, c.shown), ("sit", 1, 0.0, 0, None, None))
        self.assertIsNone(c.top)                              # no root on the host: no window made
        lw = FakeWin()
        lw.hwnd = 0x1234
        self.assertEqual(C.Critter(h, win=lw).hwnd, 0x1234)   # passed-in LayeredWindow: hwnd for topmost


if __name__ == "__main__":
    unittest.main()
