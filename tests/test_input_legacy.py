"""apply_events_legacy: InputEvents -> today's DeskCat fields. Fake app object, no Tk, no Win32 input."""
import unittest

try:
    from tests.test_input_helpers import FakeApi
except ImportError:
    from test_input_helpers import FakeApi

from deskcat import input_poll
from deskcat.contracts import InputEvent
from deskcat.geometry import HEAD


class FakeApp:
    def __init__(self):
        self.taps, self.next_paw = [], 1
        self.last_input = self.last_key = self.last_move = self.click_t = self.pet_until = -9.0
        self.password, self.last_pw_check = False, 0.0
        self.drag = None
        self.cursor = self.last_mouse = (0, 0)
        self.hearts = []
        self.head_screen = (1000, 1000)          # screen point that maps onto HEAD

    def to_reel(self, sx, sy):
        return HEAD[0] + (sx - self.head_screen[0]), HEAD[1] + (sy - self.head_screen[1])

    def spawn_heart(self, now):
        self.hearts.append(now)


class LegacyApplyTests(unittest.TestCase):
    def setUp(self):
        self.app = FakeApp()

    def apply(self, events, now):
        input_poll.apply_events_legacy(self.app, events, now)

    def test_key_down_taps_alternate_paws(self):
        self.apply([InputEvent("key_down", 1.0, label="A"), InputEvent("key_down", 1.0, label=None)], 1.0)
        self.assertEqual(self.app.taps, [(1.0, 1, "A"), (1.0, 0, None)])
        self.assertEqual((self.app.last_key, self.app.last_input, self.app.next_paw), (1.0, 1.0, 1))

    def test_taps_pruned_like_before(self):
        self.apply([InputEvent("key_down", 1.0)] * 8, 1.0)
        self.assertEqual(len(self.app.taps), 6)
        self.apply([], 1.85)
        self.assertEqual(self.app.taps, [])

    def test_activity_wakes_without_tap(self):
        self.apply([InputEvent("activity", 2.0)], 2.0)
        self.assertEqual(self.app.last_input, 2.0)
        self.assertEqual(self.app.taps, [])
        self.assertEqual(self.app.last_key, -9.0)

    def test_move_over_head_pets_unless_dragging(self):
        self.apply([InputEvent("move", 3.0, pos=(1000, 1000))], 3.0)
        self.assertEqual((self.app.last_move, self.app.pet_until, self.app.hearts), (3.0, 3.5, [3.0]))
        self.app.drag = (0, 0, 0, 0, True)
        self.apply([InputEvent("move", 4.0, pos=(1001, 1000))], 4.0)
        self.assertEqual(self.app.pet_until, 3.5)
        self.apply([InputEvent("move", 5.0, pos=(0, 0))], 5.0)      # far from the head
        self.assertEqual(self.app.last_move, 5.0)
        self.assertEqual(len(self.app.hearts), 1)

    def test_button_and_password(self):
        self.apply([InputEvent("button_down", 6.0, button=1), InputEvent("password", 6.0, on=True)], 6.0)
        self.assertEqual((self.app.click_t, self.app.password, self.app.last_pw_check), (6.0, True, 6.0))
        self.assertEqual(self.app.taps, [])

    def test_source_to_app_end_to_end(self):
        api = FakeApi()
        src = input_poll.PollInputSource(api=api)
        src.start(None)
        api.press(0x01)                            # a click: hop, no tap (B1)
        self.apply(src.drain(7.0, api.cursor), 7.0)
        api.press(0x41)
        self.apply(src.drain(7.01, api.cursor), 7.01)
        self.assertEqual([t[2] for t in self.app.taps], ["A"])
        self.assertEqual(self.app.click_t, 7.0)

    def test_drain_before_start_primes_silently(self):
        api = FakeApi()
        api.press(0x41)
        src = input_poll.PollInputSource(api=api)
        self.assertEqual(src.drain(1.0, api.cursor), [])
        api.li += 1
        self.assertEqual([e.kind for e in src.drain(1.01, api.cursor)], ["activity"])

    def test_legacy_poll_still_exported(self):
        self.assertTrue(callable(input_poll.poll))


if __name__ == "__main__":
    unittest.main()
