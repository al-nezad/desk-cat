"""Shared test doubles for the input tests (self-contained until QA's tests/helpers lands).

Importing this module points APPDATA at a temp dir and puts the worktree root on sys.path, so it
must be imported before any deskcat module. No real input is read or injected.
"""
import os
import sys
import tempfile
import unittest

os.environ["APPDATA"] = tempfile.mkdtemp(prefix="deskcat_input_test_")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


class FakeApi:
    """Scriptable get_async_key_state / last_input_tick / cursor_pos / password_focused.

    Emulates GetAsyncKeyState: bit 15 = currently down, bit 0 = pressed since the last read of that
    VK (cleared by the read).
    """

    def __init__(self):
        self.down = set()
        self.recent = set()
        self.li = 1000
        self.cursor = (500, 500)
        self.pw = False
        self.pw_raises = False
        self.reads = 0

    def press(self, vk):
        self.down.add(vk)
        self.recent.add(vk)
        self.li += 1

    def release(self, vk):
        self.down.discard(vk)
        self.li += 1

    def tap_between_polls(self, vk):
        self.recent.add(vk)
        self.li += 1

    def other_input(self):
        self.li += 1

    def get_async_key_state(self, vk):
        self.reads += 1
        s = (0x8000 if vk in self.down else 0) | (1 if vk in self.recent else 0)
        self.recent.discard(vk)
        return s

    def last_input_tick(self):
        return self.li

    def cursor_pos(self):
        return self.cursor

    def password_focused(self):
        if self.pw_raises:
            raise OSError("boom")
        return self.pw


def kinds(events):
    return [e.kind for e in events]


def keys(events):
    return [e for e in events if e.kind == "key_down"]


class HelperSelfTest(unittest.TestCase):
    def test_fake_bit0_cleared_by_read(self):
        api = FakeApi()
        api.tap_between_polls(0x41)
        self.assertEqual(api.get_async_key_state(0x41), 1)
        self.assertEqual(api.get_async_key_state(0x41), 0)


if __name__ == "__main__":
    unittest.main()
