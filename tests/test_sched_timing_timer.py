"""timing.py edges (pure) and frame_timer.py (a real waitable timer in this test process only:
no Tk, no app, no input)."""
import random
import statistics
import sys
import threading
import time
import unittest

from tests import test_sched_support as S

M = S.load()
T = M.timing
FT = M.frame_timer


class Timing(unittest.TestCase):
    def test_constants_unchanged(self):
        self.assertEqual(T.FRAME, 1 / 60)
        self.assertEqual(T.IDLE_POLL_MS, 16)
        self.assertEqual((T.CAT_BLINK, T.TAIL_BURST), ((4.3, 0.12), (7.0, 2.2)))
        self.assertEqual((T.MOUSE_BLINK, T.MOUSE_SNIFF, T.MOUSE_EAR), ((3.7, 0.13), (2.6, 0.7), (5.3, 0.25)))

    def test_in_window_semantics_unchanged(self):
        for now in (0.0, 0.119, 0.12, 4.3, 1000.0, 54321.987):
            self.assertEqual(T.in_window(now, T.CAT_BLINK), now % 4.3 < 0.12)

    def test_window_edge_is_the_next_flip(self):
        rnd = random.Random(3)
        for _ in range(2000):
            now = rnd.uniform(1e3, 1e6)
            for w in T.ANIM_WINDOWS:
                e = T.window_edge(now, w)
                self.assertGreater(e, now)
                self.assertLessEqual(e - now, w[0] + 1e-9)
                v = T.in_window(now, w)
                for f in (0.25, 0.5, 0.75):                    # no flip before the edge
                    self.assertEqual(T.in_window(now + (e - now) * f, w), v)
                self.assertNotEqual(T.in_window(e + 1e-6, w), v)   # flips right after it

    def test_next_edge_is_min(self):
        now = 12345.6789
        self.assertEqual(T.next_edge(now), min(T.window_edge(now, w) for w in T.ANIM_WINDOWS))


@unittest.skipUnless(sys.platform == "win32", "Windows waitable timers")
class RealFrameTimer(unittest.TestCase):
    def test_fires_near_deadline_without_timeBeginPeriod(self):
        hits, ev = [], threading.Event()
        t = FT.FrameTimer.create(lambda: (hits.append(time.perf_counter()), ev.set()))
        self.assertIsNotNone(t)
        late = []
        try:
            for _ in range(30):
                ev.clear()
                d = time.perf_counter() + 0.008
                self.assertTrue(t.arm_at(d))
                self.assertTrue(ev.wait(1.0))
                late.append(hits[-1] - d)
        finally:
            t.stop()
        print(f"\n    frame_timer high_res={t.high_res}: lateness median {1000 * statistics.median(late):.3f} ms, "
              f"max {1000 * max(late):.3f} ms (n={len(late)})", file=sys.stderr)
        self.assertGreaterEqual(min(late), -0.0005)
        if t.high_res:
            self.assertLess(statistics.median(late), 0.003)

    def test_rearm_replaces_previous_deadline(self):
        hits = []
        t = FT.FrameTimer.create(lambda: hits.append(time.perf_counter()))
        try:
            t.arm_at(time.perf_counter() + 0.5)
            d = time.perf_counter() + 0.01
            t.arm_at(d)
            time.sleep(0.7)
        finally:
            t.stop()
        self.assertEqual(len(hits), 1)
        self.assertLess(hits[0] - d, 0.1)

    def test_stop_is_prompt_idempotent_and_disarms(self):
        t = FT.FrameTimer.create(lambda: None)
        t0 = time.perf_counter()
        t.stop()
        t.stop()
        self.assertLess(time.perf_counter() - t0, 0.25)
        self.assertFalse(t.alive)
        self.assertFalse(t.arm_at(time.perf_counter() + 0.01))

    def test_wake_exception_does_not_kill_thread(self):
        n, ev = [0], threading.Event()

        def wake():
            n[0] += 1
            if n[0] == 2:
                ev.set()
            raise RuntimeError("main thread is not in main loop")
        t = FT.FrameTimer.create(wake)
        try:
            t.arm_at(time.perf_counter() + 0.005)
            time.sleep(0.05)
            t.arm_at(time.perf_counter() + 0.005)
            self.assertTrue(ev.wait(1.0))
            self.assertTrue(t.alive)
            self.assertEqual(t.wake_errors, 2)
        finally:
            t.stop()

    def test_fallback_to_normal_timer_then_none(self):
        real = FT._k32

        class NoHighRes:
            def __init__(self, fail_all):
                self.fail_all = fail_all

            def __getattr__(self, name):
                return getattr(real, name)

            def CreateWaitableTimerExW(self, sa, name, flags, access):
                if self.fail_all or flags & FT.CREATE_WAITABLE_TIMER_HIGH_RESOLUTION:
                    return None
                return real.CreateWaitableTimerExW(sa, name, flags, access)
        try:
            FT._k32 = NoHighRes(False)
            t = FT.FrameTimer.create(lambda: None)
            self.assertIsNotNone(t)
            self.assertFalse(t.high_res)
            t.stop()
            FT._k32 = NoHighRes(True)
            self.assertIsNone(FT.FrameTimer.create(lambda: None))
            FT._k32 = None
            self.assertIsNone(FT.FrameTimer.create(lambda: None))
        finally:
            FT._k32 = real


if __name__ == "__main__":
    unittest.main()
