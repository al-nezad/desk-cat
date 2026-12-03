"""Tests for deskcat/tray.py with a fake TrayHost (no real notification-area icon, no visible popup)."""
import collections
import unittest
from unittest import mock

from tests import helpers  # noqa: F401  (isolation first)
from tests.test_ui_fakes import FakeController

from deskcat import tray as tray_mod
from deskcat import ui_popup_menu
from deskcat import win32

Ev = collections.namedtuple("Ev", "kind x y")


class FakeHost:
    def __init__(self, on_event, wake, ok=True):
        self.on_event, self.wake, self.ok = on_event, wake, ok
        self.q, self.calls, self.error = [], [], None

    def start(self, img, tip):
        self.calls.append(("start", img.size, tip))
        return self.ok

    def set_icon(self, img):
        self.calls.append(("set_icon", img.size))

    def set_tip(self, tip):
        self.calls.append(("set_tip", tip))

    def stop(self):
        self.calls.append(("stop",))

    def emit(self, kind, x=0, y=0):
        self.q.append(Ev(kind, x, y))
        self.wake()

    def pump(self):
        n = 0
        while self.q:
            self.on_event(self.q.pop(0))
            n += 1
        return n


class TrayTests(unittest.TestCase):
    def setUp(self):
        self.ctl = FakeController()
        self.wakes, self.menus, self.system = [], [], []
        self.hosts = []

        def factory(on_event, wake):
            h = FakeHost(on_event, wake)
            self.hosts.append(h)
            return h

        p = mock.patch.object(win32, "tray_icon_size", lambda: 20, create=True)
        p.start()
        self.addCleanup(p.stop)
        self.tray = tray_mod.Tray(self.ctl, lambda: self.wakes.append(1), self.ctl.head_icon, root=None,
                                  on_system=lambda *a: self.system.append(a), host_factory=factory,
                                  show_menu=lambda root, ctl, x, y, header_icon=None: self.menus.append((x, y)))

    def test_start_uses_dpi_icon_size_and_tip(self):
        self.assertTrue(self.tray.start())
        self.assertEqual(self.hosts[0].calls[0], ("start", (20, 20), "Desk Cat"))
        self.assertTrue(self.tray.start())                     # idempotent: one host only
        self.assertEqual(len(self.hosts), 1)

    def test_start_failure_leaves_no_host(self):
        t = tray_mod.Tray(self.ctl, lambda: None, self.ctl.head_icon,
                          host_factory=lambda on, wk: FakeHost(on, wk, ok=False))
        with mock.patch("sys.stderr"):
            self.assertFalse(t.start())
        self.assertIsNone(t.host)
        self.assertEqual(t.pump(), 0)
        t.set_icon()                                            # no-ops without a host
        t.stop()

    def test_select_and_activate_open_settings(self):
        self.tray.start()
        h = self.hosts[0]
        h.emit("select", 1800, 1050)
        h.emit("activate")
        self.assertEqual(self.wakes, [1, 1])
        self.assertEqual(self.tray.pump(), 2)
        self.assertEqual([c for c in self.ctl.calls if c[0] == "open_settings"], [("open_settings",), ("open_settings",)])

    def test_menu_opens_popup_at_anchor(self):
        self.tray.start()
        self.hosts[0].emit("menu", 1850, 1040)
        self.tray.pump()
        self.assertEqual(self.menus, [(1850, 1040)])

    def test_system_events_forwarded_and_icon_refreshed(self):
        self.tray.start()
        h = self.hosts[0]
        for k in ("display", "workarea", "theme", "endsession"):
            h.emit(k, 3, 4)
        self.tray.pump()
        self.assertEqual([s[0] for s in self.system], ["display", "workarea", "theme", "endsession"])
        self.assertEqual([c[0] for c in h.calls].count("set_icon"), 2)     # display + theme

    def test_tray_visibility_event(self):
        self.tray.start()
        self.hosts[0].emit("tray", 1)
        self.tray.pump()
        self.assertTrue(self.tray.visible)
        self.hosts[0].emit("tray", 0)
        self.tray.pump()
        self.assertFalse(self.tray.visible)

    def test_tooltip_follows_state(self):
        self.tray.start()
        h = self.hosts[0]
        self.ctl.set_paused(True)
        self.tray.refresh_tip()
        self.ctl.hide_for(None)
        self.tray.refresh_tip()
        self.tray.refresh_tip()                                 # unchanged: not sent again
        self.assertEqual([c for c in h.calls if c[0] == "set_tip"],
                         [("set_tip", "Desk Cat (paused)"), ("set_tip", "Desk Cat (hidden)")])

    def test_tooltip_reports_failed_save(self):
        self.tray.start()
        self.ctl.save_ok = False
        self.tray.refresh_tip()
        self.ctl.set_paused(True)
        self.tray.refresh_tip()
        self.assertEqual([c[1] for c in self.hosts[0].calls if c[0] == "set_tip"],
                         ["Desk Cat (settings not saved)", "Desk Cat (paused) (settings not saved)"])
        self.ctl.save_ok = True
        self.ctl.set_paused(False)
        self.tray.refresh_tip()
        self.assertEqual(self.tray.tip(), "Desk Cat")

    def test_set_icon_after_coat_change(self):
        self.tray.start()
        self.ctl.set_settings(coat="calico")
        self.tray.set_icon()
        self.assertIn(("set_icon", (20, 20)), self.hosts[0].calls)

    def test_stop_closes_menu_and_host(self):
        self.tray.start()
        with mock.patch.object(ui_popup_menu, "close_app_menu") as close:
            self.tray.stop()
        close.assert_called_once()
        self.assertEqual(self.hosts[0].calls[-1], ("stop",))
        self.assertIsNone(self.tray.host)


class AppMenuTests(unittest.TestCase):
    def test_show_app_menu_failure_returns_none(self):
        ctl = FakeController()
        with mock.patch.object(ui_popup_menu.PopupMenu, "open_at", side_effect=OSError("no DIB")), \
                mock.patch("sys.stderr"):
            self.assertIsNone(ui_popup_menu.show_app_menu(None, ctl, 10, 10))
        self.assertIsNone(ui_popup_menu._current)


if __name__ == "__main__":
    unittest.main()
