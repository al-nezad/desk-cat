"""input_poll: B1/B2/B3 fixes, gating, labels, password. Fake facade only."""
import unittest

try:
    from tests.test_input_helpers import FakeApi, keys, kinds
except ImportError:
    from test_input_helpers import FakeApi, keys, kinds

from deskcat import input_poll

A, B = 0x41, 0x42


class PollTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        self.src = input_poll.PollInputSource(api=self.api)
        self.assertTrue(self.src.start(None))
        self.t = 10.0

    def drain(self, dt=0.008):
        self.t += dt
        return self.src.drain(self.t, self.api.cursor)

    def test_key_press_taps_once_with_label(self):
        self.api.press(A)
        ev = self.drain()
        self.assertEqual([(e.label, e.guessed) for e in keys(ev)], [("A", False)])
        for _ in range(20):                                    # held: no repeat taps
            self.api.li += 1
            self.assertEqual(keys(self.drain()), [])
        self.api.release(A)
        self.assertEqual(keys(self.drain()), [])
        self.api.press(A)
        self.assertEqual(len(keys(self.drain())), 1)

    def test_quick_key_between_polls_is_labelled_guess(self):
        self.api.tap_between_polls(B)
        ev = keys(self.drain())
        self.assertEqual([(e.label, e.guessed) for e in ev], [("B", True)])

    def test_quick_tap_rate_limited_per_key(self):
        self.api.tap_between_polls(A)
        self.assertEqual(len(keys(self.drain(0.008))), 1)
        self.api.tap_between_polls(A)
        self.assertEqual(len(keys(self.drain(0.02))), 0)      # 20 ms later: suppressed
        self.api.tap_between_polls(A)
        self.assertEqual(len(keys(self.drain(0.05))), 1)      # 70 ms after the first: accepted

    def test_b1_stationary_click_never_taps(self):
        self.api.press(0x01)                                    # left button down
        ev = self.drain()
        self.api.release(0x01)
        ev += self.drain()
        self.assertEqual(keys(ev), [])
        self.assertEqual([e.button for e in ev if e.kind == "button_down"], [1])
        self.assertIn("activity", kinds(ev))

    def test_b1_click_between_polls_hops_but_never_taps(self):
        self.api.tap_between_polls(0x02)                        # right click fully between two polls
        ev = self.drain()
        self.assertEqual(keys(ev), [])
        self.assertEqual([e.button for e in ev if e.kind == "button_down"], [2])

    def test_b2_edge_push_and_wheel_never_tap(self):
        ev = []
        for _ in range(60):                                     # input every poll, cursor pinned
            self.api.other_input()
            ev += self.drain()
        self.assertEqual(keys(ev), [])
        self.assertEqual(kinds(ev).count("activity"), 60)
        self.assertNotIn("move", kinds(ev))

    def test_b3_slow_movement_detected(self):
        ev = []
        x, y = self.api.cursor
        for i in range(1, 11):                                  # 1 px per poll, 10 polls
            self.api.cursor = (x + i, y)
            ev += self.drain()
        moves = [e.pos for e in ev if e.kind == "move"]
        self.assertEqual(moves, [(x + 2, y), (x + 4, y), (x + 6, y), (x + 8, y), (x + 10, y)])

    def test_no_move_without_cursor_change(self):
        self.assertNotIn("move", kinds(self.drain()))

    def test_gate_skips_scan_when_idle(self):
        self.drain()
        self.api.reads = 0
        self.drain()
        self.assertEqual(self.api.reads, 2)                     # only the two mouse buttons

    def test_held_at_start_does_not_tap(self):
        api = FakeApi()
        api.press(A)
        src = input_poll.PollInputSource(api=api)
        src.start(None)
        api.li += 1
        self.assertEqual(keys(src.drain(1.0, api.cursor)), [])

    def test_resync_forgets_pending(self):
        self.api.tap_between_polls(A)
        self.api.tap_between_polls(0x01)
        self.src.resync(self.t, self.api.cursor)
        ev = self.drain()
        self.assertEqual(keys(ev), [])
        self.assertNotIn("button_down", kinds(ev))

    def test_letters_off_redacts(self):
        self.src.labels_enabled = False
        self.api.press(A)
        self.assertEqual([e.label for e in keys(self.drain())], [None])

    def test_password_checked_on_key_press(self):
        self.drain()                                            # periodic check done: password False
        self.api.pw = True
        self.api.press(A)
        ev = self.drain(0.01)                                   # well inside the 0.3 s period
        self.assertEqual(kinds(ev)[:2], ["password", "key_down"])
        self.assertTrue(ev[0].on)
        self.assertIsNone(keys(ev)[0].label)

    def test_password_check_failure_fails_closed(self):
        self.api.pw_raises = True
        self.api.press(A)
        self.assertIsNone(keys(self.drain())[0].label)

    def test_periodic_password_change(self):
        self.drain()
        self.api.pw = True
        ev = self.drain(0.31)
        self.assertEqual([(e.kind, e.on) for e in ev if e.kind == "password"], [("password", True)])
        self.api.pw = False
        ev = self.drain(0.31)
        self.assertEqual([(e.kind, e.on) for e in ev if e.kind == "password"], [("password", False)])

    def test_labels_whitelist_only(self):
        for vk in (0x0D, 0x20, 0xBA, 0x08, 0x70):               # Enter, Space, ;, Backspace, F1
            self.api.press(vk)
            ev = keys(self.drain())
            self.assertEqual([e.label for e in ev], [None])
            self.api.release(vk)
            self.drain()
        self.api.press(0x63)                                    # numpad 3
        self.assertEqual([e.label for e in keys(self.drain())], ["3"])


if __name__ == "__main__":
    unittest.main()
