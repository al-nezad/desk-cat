"""input_raw: structs, parser, key tracker, threaded loopback, fallback, lifecycle.

No real input is read or injected. The loopback tests post a private message (WM_TEST_INPUT) to the
source's OWN message-only window; a test reader turns its lparam into a synthetic keyboard record,
which then goes through the real thread, window procedure, tracker, privacy filter and queue.
Only RealRegistrationTest registers for real keyboard Raw Input (for ~0.1 s, letters disabled,
events never inspected or printed) to check the ctypes registration path.
"""
import ctypes
import threading
import time
import unittest

try:
    from tests.test_input_helpers import FakeApi, keys, kinds
except ImportError:
    from test_input_helpers import FakeApi, keys, kinds

from deskcat import input_poll, input_raw

R = input_raw
A_MAKE, A_VK = 0x1E, 0x41
B_MAKE, B_VK = 0x30, 0x42


def record(make, flags, vkey, dwtype=R.RIM_TYPEKEYBOARD):
    ri = R.RAWINPUT()
    ri.header.dwType = dwtype
    ri.header.dwSize = ctypes.sizeof(R.RAWINPUT)
    ri.data.keyboard.MakeCode, ri.data.keyboard.Flags, ri.data.keyboard.VKey = make, flags, vkey
    return bytes(ri)


class StructTests(unittest.TestCase):
    def test_sizes_x64(self):
        self.assertEqual(ctypes.sizeof(ctypes.c_void_p), 8)
        self.assertEqual([ctypes.sizeof(c) for c in (R.RAWINPUTDEVICE, R.RAWINPUTHEADER, R.RAWKEYBOARD,
                                                      R.RAWMOUSE, R.RAWINPUT)], [16, 24, 16, 24, 48])
        self.assertEqual(R.RAWINPUT.data.offset, 24)

    def test_parse_keyboard(self):
        self.assertEqual(R.parse_rawinput(record(A_MAKE, R.RI_KEY_BREAK, A_VK)), (A_MAKE, 1, A_VK))

    def test_parse_rejects_mouse_and_short(self):
        self.assertIsNone(R.parse_rawinput(record(0, 0, 0, dwtype=0)))
        self.assertIsNone(R.parse_rawinput(b"\0" * 20))

    def test_normalize_backend(self):
        self.assertEqual([R.normalize_backend(v) for v in ("raw", "RawInput", "poll", "polling", "x", None)],
                         ["raw", "raw", "poll", "poll", "poll", "poll"])


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.k = R.KeyTracker()

    def test_repeat_suppressed(self):
        self.assertTrue(self.k.feed(A_MAKE, 0, A_VK, 0.0))
        self.assertFalse(any(self.k.feed(A_MAKE, 0, A_VK, 0.5 + i * 0.03) for i in range(20)))
        self.assertFalse(self.k.feed(A_MAKE, R.RI_KEY_BREAK, A_VK, 1.2))
        self.assertTrue(self.k.feed(A_MAKE, 0, A_VK, 1.3))

    def test_left_right_ctrl_distinct(self):
        self.assertTrue(self.k.feed(0x1D, 0, 0x11, 0.0))
        self.assertTrue(self.k.feed(0x1D, R.RI_KEY_E0, 0x11, 0.1))

    def test_fake_keys_ignored(self):
        self.assertFalse(self.k.feed(0x2A, R.RI_KEY_E0, 0x10, 0.0))   # fake shift
        self.assertFalse(self.k.feed(0x36, R.RI_KEY_E0, 0x10, 0.0))
        self.assertFalse(self.k.feed(0x45, 0, 0xFF, 0.0))             # VK 0xFF
        self.assertEqual(self.k.down, {})
        self.assertTrue(self.k.feed(0x2A, 0, 0x10, 0.0))              # real left shift still taps

    def test_pause_e1(self):
        self.assertTrue(self.k.feed(0x1D, R.RI_KEY_E1, 0x13, 0.0))
        self.assertFalse(self.k.feed(0x1D, R.RI_KEY_E1 | R.RI_KEY_BREAK, 0x13, 0.01))

    def test_vk_packet_keeps_no_character(self):
        self.assertTrue(self.k.feed(0x00E9, 0, R.VK_PACKET, 0.0))     # MakeCode = 'é'
        self.assertNotIn(0x00E9, self.k.down)
        self.assertEqual(list(self.k.down), [0x10000 | R.VK_PACKET])

    def test_lost_break_recovered_by_sweep(self):
        self.k.feed(A_MAKE, 0, A_VK, 0.0)
        self.k.sweep(1.0, lambda vk: False)
        self.assertIn(A_MAKE, self.k.down)                             # too early
        self.k.sweep(1.3, lambda vk: True)
        self.assertIn(A_MAKE, self.k.down)                             # still physically held
        self.k.sweep(1.3, lambda vk: False)
        self.assertEqual(self.k.down, {})
        self.assertTrue(self.k.feed(A_MAKE, 0, A_VK, 1.4))


class Loopback:
    """A RawKeyboardSource with a fake registration and a synthetic-record reader."""

    def __init__(self, api=None, wake=None, register=lambda hwnd: True):
        self.records = {}
        self.n = 0
        self.api = api or FakeApi()
        self.src = R.RawKeyboardSource(api=self.api, register=register, unregister=lambda hwnd: None,
                                       test_reader=self.records.pop)
        self.ok = self.src.start(wake)

    def send(self, make, flags, vkey):
        self.n += 1
        self.records[self.n] = R.parse_rawinput(record(make, flags, vkey))
        R.post_message(self.src.hwnd, R.WM_TEST_INPUT, 0, self.n)

    def settle(self, timeout=1.0):
        end = time.perf_counter() + timeout
        while self.records and time.perf_counter() < end:
            time.sleep(0.002)
        time.sleep(0.01)

    def drain(self):
        return self.src.drain(time.perf_counter(), self.api.cursor)


class LoopbackTests(unittest.TestCase):
    def setUp(self):
        self.wakes = 0
        self.lb = Loopback(wake=self._wake)
        self.assertTrue(self.lb.ok)

    def tearDown(self):
        self.lb.src.stop()

    def _wake(self):
        self.wakes += 1

    def test_typing_through_thread(self):
        lb = self.lb
        lb.send(A_MAKE, 0, A_VK)
        for _ in range(5):
            lb.send(A_MAKE, 0, A_VK)                                   # auto-repeat
        lb.send(A_MAKE, R.RI_KEY_BREAK, A_VK)
        lb.send(B_MAKE, 0, B_VK)
        lb.send(B_MAKE, R.RI_KEY_BREAK, B_VK)
        lb.settle()
        ev = keys(lb.drain())
        self.assertEqual([e.label for e in ev], ["A", "B"])
        self.assertEqual(self.wakes, 2)
        self.assertEqual(lb.src.active_backend, "raw")
        self.assertEqual(lb.src.errors, 0)

    def test_password_and_letters_off_redact_at_key_time(self):
        lb = self.lb
        lb.api.pw = True
        lb.send(A_MAKE, 0, A_VK)
        lb.settle()
        ev = lb.drain()
        self.assertEqual(kinds(ev)[:2], ["password", "key_down"])
        self.assertIsNone(keys(ev)[0].label)
        lb.api.pw = False
        lb.src.labels_enabled = False
        lb.send(B_MAKE, 0, B_VK)
        lb.settle()
        self.assertEqual([e.label for e in keys(lb.drain())], [None])

    def test_old_events_dropped_and_queue_bounded(self):
        lb = self.lb
        for i in range(40):
            lb.send(0x10 + i, 0, 0x41 + (i % 26))
            lb.send(0x10 + i, R.RI_KEY_BREAK, 0x41 + (i % 26))
        lb.settle()
        self.assertLessEqual(len(lb.src._queue), R.QUEUE_MAX)
        self.assertEqual(keys(lb.src.drain(time.perf_counter() + R.MAX_AGE + 0.1, lb.api.cursor)), [])

    def test_wake_exception_swallowed(self):
        lb = Loopback(wake=lambda: (_ for _ in ()).throw(RuntimeError("main thread is not in main loop")))
        try:
            lb.send(A_MAKE, 0, A_VK)
            lb.settle()
            self.assertEqual(len(keys(lb.drain())), 1)
            self.assertEqual(lb.src.errors, 0)
        finally:
            lb.src.stop()

    def test_wheel_click_activity_from_poller(self):
        lb = self.lb
        lb.api.other_input()
        lb.api.tap_between_polls(0x01)
        ev = lb.drain()
        self.assertEqual(keys(ev), [])
        self.assertIn("activity", kinds(ev))
        self.assertIn("button_down", kinds(ev))

    def test_thread_death_switches_to_poll(self):
        lb = self.lb
        R._user32.PostThreadMessageW(lb.src._tid, R.WM_QUIT, 0, 0)   # kill the loop, not via stop()
        lb.src._thread.join(1.0)
        lb.api.press(A_VK)
        lb.drain()                                                      # switches; held key primed
        self.assertEqual(lb.src.active_backend, "poll")
        self.assertEqual(lb.src.failure, "raw input thread exited")
        lb.api.press(B_VK)
        self.assertEqual([e.label for e in keys(lb.drain())], ["B"])


class FallbackAndLifecycleTests(unittest.TestCase):
    def test_registration_failure(self):
        lb = Loopback(register=lambda hwnd: False)
        self.assertFalse(lb.ok)
        self.assertTrue(lb.src.failure.startswith("RegisterRawInputDevices failed"))
        self.assertFalse(lb.src._thread.is_alive())

    def test_factory_falls_back(self):
        original = R.RawKeyboardSource

        class Failing(original):
            def __init__(self, api=None):
                super().__init__(api=api, register=lambda hwnd: False, unregister=lambda hwnd: None)

        R.RawKeyboardSource = Failing
        try:
            src = R.start_input_source("rawinput", None, api=FakeApi())
        finally:
            R.RawKeyboardSource = original
        self.assertIsInstance(src, input_poll.PollInputSource)
        self.assertTrue(src.failure.startswith("RegisterRawInputDevices failed"))
        self.assertIsInstance(R.start_input_source("poll", None, api=FakeApi()), input_poll.PollInputSource)

    def test_start_stop_cycles_leave_nothing(self):
        base = threading.active_count()
        for _ in range(20):
            lb = Loopback()
            self.assertTrue(lb.ok)
            lb.src.stop()
            lb.src.stop()                                               # idempotent
            self.assertFalse(lb.src._thread.is_alive())
        self.assertEqual(threading.active_count(), base)


class RealRegistrationTest(unittest.TestCase):
    """Registers keyboard Raw Input for real, then removes it. Reads no events (letters disabled)."""

    def test_register_and_remove(self):
        src = R.RawKeyboardSource(api=FakeApi())
        src.labels_enabled = False
        try:
            self.assertTrue(src.start(None), src.failure)
            self.assertEqual(R.registered_keyboard_target(), src.hwnd)
        finally:
            src.stop()
            src._queue.clear()
        self.assertIsNone(R.registered_keyboard_target())


if __name__ == "__main__":
    unittest.main()
