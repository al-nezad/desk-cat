"""Offline scheduler tests (Animation): fake clock, fake root.after, fake frame timer.
Run from the repo root: python -m unittest discover -s tests -t ."""
import contextlib
import io
import math
import unittest

from tests import test_sched_support as S

M = S.load()


def setUpModule():
    S.patch_win32()


def tearDownModule():
    S.restore_win32()
F = M.timing.FRAME


def on_grid(t, t0, tol=1e-9):
    k = (t - t0) / F
    return abs(k - round(k)) * F < tol


class FixedDeadlines(unittest.TestCase):
    def check_grid(self, app, n_min):
        targets = [t for _, t in app.draws]
        self.assertGreaterEqual(len(targets), n_min)
        for a, b in zip(targets, targets[1:]):
            self.assertAlmostEqual(b - a, F, delta=1e-9)
        self.assertAlmostEqual(targets[-1] - targets[0], (len(targets) - 1) * F, delta=1e-7)   # no drift

    def test_highres_60fps_exact_targets_no_drift(self):
        clock, app, s = S.make(M)
        S.run(clock, app, s, clock.t + 10)
        self.assertEqual(s.mode, "highres")
        self.assertGreaterEqual(len(app.draws), 599)
        t0 = app.draws[1][0] - 0.0004
        for wall, target in app.draws[1:]:
            self.assertEqual(target, max(wall, target))         # late wake renders for now ...
            k = (target - t0) / F
            self.assertLess(abs(k - round(k)) * F, 0.0004 + 1e-9)   # ... which is the deadline + timer lateness
        walls = [w for w, _ in app.draws]
        self.assertAlmostEqual(walls[-1] - walls[1], (len(walls) - 2) * F, delta=1e-6)   # no drift

    def test_legacy_early_wakes_still_render_for_the_deadline(self):
        clock, app, s = S.make(M, timer=False)                  # after(int ms) truncation wakes early
        S.run(clock, app, s, clock.t + 10)
        self.assertEqual(s.mode, "legacy")
        self.check_grid(app, 599)
        early = [target - wall for wall, target in app.draws if wall < target]
        self.assertTrue(early)                                  # some ticks really were early...
        self.assertLessEqual(max(early), M.scheduler.EARLY + 1e-12)   # ...by at most 1.5 ms

    def test_highres_jittery_timer_no_drift(self):
        clock, app, s = S.make(M)
        S.run(clock, app, s, clock.t + 3, timer_latency=0.0012)  # p99-ish lateness from report 03
        targets = [t for _, t in app.draws]
        self.assertGreaterEqual(len(targets), 179)
        self.assertAlmostEqual(targets[-1] - targets[1], (len(targets) - 2) * F, delta=1e-6)

    def test_never_renders_for_a_time_before_this_ticks_poll(self):
        for timer in (True, False):
            clock, app, s = S.make(M, timer=timer)
            S.run(clock, app, s, clock.t + 1, timer_latency=0.003)
            polled = set(app.polls)
            for wall, target in app.draws:
                self.assertGreaterEqual(target, wall)            # target >= the now that poll() stamped


class Lateness(unittest.TestCase):
    def run_stall(self, timer, stall):
        cost = lambda i: stall if i == 30 else 0.0012
        clock, app, s = S.make(M, timer=timer, cost=cost)
        S.run(clock, app, s, clock.t + 3)
        walls = [w for w, _ in app.draws]
        gaps = [b - a for a, b in zip(walls, walls[1:])]
        self.assertGreaterEqual(min(gaps), F / 2 - 1e-9, "double render after a late frame")
        t0 = app.draws[0][1]
        after = [t for w, t in app.draws[32:]]
        lat = 0.0004 if timer else 0.0
        for t in after:                                          # deadlines stayed on the 60 Hz grid
            k = (t - t0) / F
            self.assertLess((k - math.floor(k + 1e-9)) * F, lat + 1e-9 + (0 if timer else 1e-9))
        return app

    def test_no_double_render_after_1_5_frame_stall_highres(self):
        self.run_stall(True, 0.025)

    def test_no_double_render_after_1_5_frame_stall_legacy(self):
        self.run_stall(False, 0.025)

    def test_long_stall_resyncs_without_burst(self):
        app = self.run_stall(True, 0.2)
        walls = [w for w, _ in app.draws]
        burst = [b - a for a, b in zip(walls, walls[1:]) if b - a < F * 0.9]
        self.assertLessEqual(len(burst), 1)                     # at most one short gap while re-phasing


class Faults(unittest.TestCase):
    def test_throwing_frame_advances_and_is_throttled(self):
        for timer in (True, False):
            clock, app, s = S.make(M, timer=timer)

            def boom(t):
                app.draws.append((clock.t, t))
                raise ValueError("bad frame")
            app.draw_frame = boom
            start_nf = None
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                S.run(clock, app, s, clock.t + 2)
            ticks_per_s = s.ticks / 2
            self.assertLess(ticks_per_s, 130, f"retry storm (timer={timer})")
            self.assertGreater(len(app.draws), 100)              # frames keep being attempted at ~60 Hz
            lines = err.getvalue().strip().splitlines()
            self.assertEqual(len(lines), 1, lines)               # same error printed once per 5 s
            self.assertIn("frame error: ValueError at test_scheduler.py:", lines[0])
            self.assertNotIn("bad frame", lines[0])                    # str(ex) never printed (no key data)
            self.assertGreater(s.errors.suppressed, 100)

    def test_throwing_poll_while_awake_does_not_spin(self):
        for timer in (True, False):
            clock, app, s = S.make(M, timer=timer)
            S.run(clock, app, s, clock.t + 0.2)                 # renderer awake, deadlines running
            t0 = s.ticks
            app.poll = lambda now: 1 / 0
            with contextlib.redirect_stderr(io.StringIO()):
                S.run(clock, app, s, clock.t + 1)
            self.assertLessEqual(s.ticks - t0, 70, f"timer={timer}")

    def test_error_log_never_contains_exception_text(self):
        th = M.scheduler.ErrorThrottle(S.Clock())
        err = io.StringIO()
        try:
            {}["SECRET-A"]
        except KeyError as ex:
            with contextlib.redirect_stderr(err):
                th.report(ex)
        self.assertNotIn("SECRET", err.getvalue())
        self.assertIn("KeyError at test_scheduler.py:", err.getvalue())


class Sleep(unittest.TestCase):
    def test_sleeps_after_two_static_frames_and_arms_next_edge(self):
        clock, app, s = S.make(M, animating=lambda now: False, changed=lambda t: False)
        app.next_change = lambda now: now + 0.005
        app.active = True                                       # renderer awake, nothing animating
        s._sync_period()
        app.next_frame = clock.t
        S.run(clock, app, s, clock.t + 0.2)
        self.assertFalse(app.active)
        self.assertEqual(len(app.draws), 2)
        gaps = [b - a for a, b in zip(s.timer.arms, s.timer.arms[1:])][5:]
        self.assertTrue(all(abs(g - 0.005) < 0.0006 for g in gaps), gaps[:5])   # woke at each edge

    def test_asleep_default_arms_min_of_idle_poll_and_window_edge(self):
        clock, app, s = S.make(M, animating=lambda now: False, changed=lambda t: False)
        app.tick()
        armed = s.timer.armed
        expect = min(clock.t + M.timing.IDLE_POLL, M.timing.next_edge(clock.t))
        self.assertAlmostEqual(armed, expect, delta=1e-9)
        self.assertLessEqual(armed - clock.t, M.timing.IDLE_POLL + 1e-12)   # never the old 31 ms

    def test_wakes_exactly_on_blink_edge(self):
        blink = M.timing.CAT_BLINK
        clock, app, s = S.make(M, animating=lambda now: M.timing.in_window(now, blink), changed=lambda t: True)
        app.next_change = lambda now: M.timing.window_edge(now, blink)
        clock.t = 4.3 * 1000 + 1.0                              # 3.3 s before a blink starts
        S.run(clock, app, s, clock.t + 3.4)
        first = app.draws[0][0]
        self.assertAlmostEqual(first, 4.3 * 1001, delta=0.001)  # first blink frame within 1 ms of the edge


class WakeAndChain(unittest.TestCase):
    def chain_count(self, app, s):
        return sum(1 for (_, _, fn) in app.root.q.values() if fn == app.tick)

    def test_waker_coalesces(self):
        clock, app, s = S.make(M)
        app.tick()
        n0 = len(app.root.q)
        results = [s.waker.wake() for _ in range(5)]
        self.assertEqual(results, [True, False, False, False, False])
        self.assertEqual(len(app.root.q), n0 + 1)

    def test_exactly_one_chain_at_all_times(self):
        clock, app, s = S.make(M)
        counts = []

        def check():
            counts.append(self.chain_count(app, s))
            if len(counts) % 7 == 0:
                s.waker.wake()                                  # input-thread wakes mixed in
        S.run(clock, app, s, clock.t + 2, on_event=check)
        self.assertLessEqual(max(counts), 1)
        self.assertGreater(s.waker.wakes, 100)

    def test_input_wake_while_awake_polls_but_does_not_render_extra(self):
        clock, app, s = S.make(M)
        S.run(clock, app, s, clock.t + 0.5)
        n_draw, n_poll = len(app.draws), len(app.polls)
        clock.t = app.next_frame - 0.006                        # mid-frame key press
        s.waker.wake()
        aid, (_, _, fn) = max(app.root.q.items(), key=lambda kv: kv[1][1])
        del app.root.q[aid]
        fn()
        self.assertEqual(len(app.draws), n_draw)
        self.assertEqual(len(app.polls), n_poll + 1)
        self.assertLessEqual(self.chain_count(app, s), 1)

    def test_waker_failure_resets_pending(self):
        clock, app, s = S.make(M)
        app.root.fail = RuntimeError("main thread is not in main loop")
        self.assertFalse(s.waker.wake())
        self.assertFalse(s.waker.pending)
        self.assertEqual(s.waker.failures, 1)
        app.root.fail = None
        self.assertTrue(s.waker.wake())

    def test_host_methods_looked_up_at_call_time(self):
        clock, app, s = S.make(M)
        S.run(clock, app, s, clock.t + 0.1)
        seen = []
        app.draw_frame = lambda t: seen.append(t) or True
        S.run(clock, app, s, clock.t + 0.1)
        self.assertGreater(len(seen), 4)

    def test_patched_app_tick_drives_the_chain(self):
        clock, app, s = S.make(M)
        calls = []
        orig = app.tick
        app.tick = lambda: (calls.append(1), orig())
        S.run(clock, app, s, clock.t + 0.2)
        self.assertGreater(len(calls), 10)


class Seams(unittest.TestCase):
    """QA's tests patch deskcat.scheduler.time / cursor_pos / FrameTimer (module attributes, call time)."""

    def test_module_time_cursor_and_frametimer_seams(self):
        import types
        sch = M.scheduler
        clock = S.Clock(5000.0)
        app = S.FakeApp(sch, clock)
        app.cursor = None
        saved = sch.time, sch.cursor_pos, sch.FrameTimer
        try:
            sch.time = types.SimpleNamespace(perf_counter=clock)
            sch.cursor_pos = lambda: (11, 22)
            sch.FrameTimer = None
            self.assertFalse(sch.start(app))                    # FrameTimer=None -> pure after() mode
            self.assertEqual(sch.get(app).mode, "legacy")
            app.tick()
            self.assertEqual(app.polls, [5000.0])               # clock seam used
            self.assertEqual(app.cursor, (11, 22))              # cursor seam used
            self.assertEqual(len(app.root.q), 1)                # exactly one root.after follow-up
        finally:
            sch.time, sch.cursor_pos, sch.FrameTimer = saved


class Period(unittest.TestCase):
    def test_legacy_holds_period_only_while_awake_and_balanced(self):
        M.win32.winmm.__init__()
        state = {"anim": True}
        clock, app, s = S.make(M, timer=False, animating=lambda now: state["anim"], changed=lambda t: state["anim"])
        S.run(clock, app, s, clock.t + 0.5)
        self.assertEqual(M.win32.winmm.depth, 1)
        state["anim"] = False
        S.run(clock, app, s, clock.t + 0.5)
        self.assertEqual(M.win32.winmm.depth, 0)
        self.assertEqual("".join(M.win32.winmm.calls), "BE")
        s.stop()
        self.assertEqual(M.win32.winmm.depth, 0)

    def test_highres_never_touches_period(self):
        M.win32.winmm.__init__()
        clock, app, s = S.make(M)
        S.run(clock, app, s, clock.t + 0.5)
        s.stop()
        self.assertEqual(M.win32.winmm.calls, [])

    def test_normal_waitable_timer_keeps_period_while_awake(self):
        M.win32.winmm.__init__()
        clock, app, s = S.make(M, highres=False)
        S.run(clock, app, s, clock.t + 0.3)
        self.assertEqual(s.mode, "timer")
        self.assertEqual(M.win32.winmm.depth, 1)
        s.stop()
        self.assertEqual(M.win32.winmm.depth, 0)

    def test_timer_death_falls_back_to_legacy(self):
        M.win32.winmm.__init__()
        clock, app, s = S.make(M)
        S.run(clock, app, s, clock.t + 0.3)
        n = len(app.draws)
        s.timer.alive = False
        S.run(clock, app, s, clock.t + 1.0)
        self.assertEqual(s.mode, "legacy")
        self.assertGreater(len(app.draws) - n, 55)              # still ~60 fps via after()
        self.assertEqual(M.win32.winmm.depth, 1)                # period taken while awake
        s.stop()
        self.assertEqual(M.win32.winmm.depth, 0)

    def test_stop_ends_chain_and_ignores_late_kick(self):
        clock, app, s = S.make(M)
        S.run(clock, app, s, clock.t + 0.2)
        s.waker.wake()
        s.stop()
        ticks = s.ticks
        for _, _, fn in list(app.root.q.values()):
            fn()
        self.assertEqual(s.ticks, ticks)
        self.assertFalse(app.active)


if __name__ == "__main__":
    unittest.main()
