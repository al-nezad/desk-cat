"""Updates page, sidebar badge and the popup's "Update available" item (FakeController; nothing shown)."""
import datetime
import time
import tkinter as tk
import unittest

from tests import helpers  # noqa: F401  (isolation first)
from tests.test_ui_fakes import FakeController

from deskcat import ui_popup_menu as P
from deskcat import ui_settings as US
from deskcat import ui_theme as T
from deskcat import ui_widgets as W

NOTES = "## What's new\n- The cat can now update itself.\n- Smoother tail.\n\nThanks for using Desk Cat!"
AVAILABLE = dict(state="available", latest="v1.2.0", notes=NOTES, size=22_230_000)


class HelperTests(unittest.TestCase):
    def test_clean_version_and_size(self):
        self.assertEqual(US.clean_version("v1.2.0"), "1.2.0")
        self.assertEqual(US.clean_version(None), "")
        self.assertEqual(US.fmt_size(22_230_000), "21.2 MB")
        self.assertEqual(US.fmt_size(None), "")

    def test_fmt_checked(self):
        now = datetime.datetime(2026, 12, 5, 15, 0)
        self.assertEqual(US.fmt_checked(datetime.datetime(2026, 12, 5, 14, 5).timestamp(), now), "14:05")
        self.assertEqual(US.fmt_checked(datetime.datetime(2026, 12, 4, 9, 0).timestamp(), now), "yesterday")
        self.assertEqual(US.fmt_checked(datetime.datetime(2026, 12, 1, 9, 0).timestamp(), now), "1 Dec")
        self.assertEqual(US.fmt_checked("bad", now), "")

    def test_progress_text(self):
        self.assertEqual(US.progress_text(dict(state="downloading", size=22_230_000, progress=0.45)),
                         "Downloading 21.2 MB… 45%")
        self.assertEqual(US.progress_text(dict(state="installing")), "Installing… Desk Cat will restart")
        self.assertEqual(US.progress_text(dict(AVAILABLE)), "Download size 21.2 MB")
        self.assertEqual(US.progress_text(dict(state="none")), "")

    def test_errors_are_friendly(self):
        raw = "URLError: <urlopen error [Errno 11001] getaddrinfo failed>"
        self.assertNotIn("Errno", US.friendly_error(dict(error=raw)))
        self.assertIn("internet", US.friendly_error(dict(error=raw)))
        self.assertIn("damaged", US.friendly_error(dict(error="sha256 mismatch", latest="1.2.0")))


class NotesBoxTests(unittest.TestCase):
    def test_hard_wrapped_lines_are_joined(self):
        text = ("## What's new\n- **Fixed: one.** It said\n  more words here.\n- Two\n\nPlain para\ncontinues.")
        self.assertEqual(W.unwrap(text), ["## What's new", "- **Fixed: one.** It said more words here.", "- Two",
                                          "", "Plain para continues."])
        h = W.Host(W.MemorySurface(), T.Theme(1.0))
        box = h.add(W.NotesBox(0, 0, 548, 150, text))
        lines = [s for s, _, _ in box.lines(h.theme)]
        self.assertIn("• Fixed: one. It said more words here.", lines)


    def test_bullets_headings_and_scroll(self):
        h = W.Host(W.MemorySurface(), T.Theme(1.0))
        box = h.add(W.NotesBox(0, 0, 548, 150, "\n".join(f"- item {i}" for i in range(40))))
        lines = box.lines(h.theme)
        self.assertTrue(lines[0][0].startswith("• "))
        self.assertGreater(box.max_scroll(), 0)
        self.assertTrue(h.wheel(10, 10, -120))                 # wheel down
        self.assertEqual(box.scroll, 3)
        box.on_key("End")
        self.assertEqual(box.scroll, box.max_scroll())
        box.on_key("Home")
        self.assertEqual(box.scroll, 0)
        box.set_text("# Title\n**bold** `code`")
        self.assertEqual([(s, w) for s, w, _ in box.lines(h.theme)], [("Title", 800), ("bold code", 600)])
        self.assertEqual(box.scroll, 0)


class UpdatesPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        self.ctl = FakeController()
        self.w = US.SettingsWindow(self.root, self.ctl, scale=1.0, version="1.1.0", page="updates")
        self.h = self.w.host

    def tearDown(self):
        self.w.close()

    def click(self, wd):
        self.h.pointer_down(wd.x + 10, wd.y + 10)
        self.h.pointer_up(wd.x + 10, wd.y + 10)

    def test_opens_on_updates_page_with_four_nav_items(self):
        self.assertEqual(self.w.page, "updates")
        self.assertEqual(list(self.w.nav), ["look", "behaviour", "ai", "updates", "about"])
        self.assertTrue(self.w.nav["updates"].selected)

    def test_up_to_date(self):
        self.ctl.set_update(state="none", checked_at=time.time())
        self.assertTrue(self.w.upd_status.text.startswith("You're up to date · checked "))
        self.assertEqual(self.w.upd_title.text, "Desk Cat 1.1.0")
        self.assertFalse(self.w.nav["updates"].badge)
        for wd in (self.w.upd_btn, self.w.upd_notes, self.w.upd_bar, self.w.upd_source):
            self.assertFalse(wd.visible)
        self.click(self.w.upd_check)
        self.assertEqual(self.ctl.calls[-1], ("check_updates_now",))

    def test_available_shows_badge_notes_and_update_now(self):
        self.ctl.set_update(**AVAILABLE)
        self.assertTrue(self.w.nav["updates"].badge)
        self.assertEqual(self.w.upd_status.text, "Desk Cat 1.2.0 is available")
        self.assertTrue(self.w.upd_notes.visible and self.w.upd_btn.visible)
        self.assertEqual(self.w.upd_notes_h.text, "What's new in Desk Cat 1.2.0")
        self.assertEqual(self.w.upd_prog.text, "Download size 21.2 MB")
        self.assertFalse(self.w.upd_bar.visible)
        self.click(self.w.upd_btn)
        self.assertEqual(self.ctl.calls[-1], ("install_update",))

    def test_badge_visible_from_other_pages(self):
        self.w.set_page("look")
        self.ctl.set_update(**AVAILABLE)
        self.assertTrue(self.w.nav["updates"].badge)
        self.assertFalse(self.w.upd_btn.visible)              # not on this page
        self.w.set_page("updates")
        self.assertTrue(self.w.upd_btn.visible)

    def test_downloading_and_installing(self):
        self.ctl.set_update(**dict(AVAILABLE, state="downloading", progress=0.45))
        self.assertEqual(self.w.upd_prog.text, "Downloading 21.2 MB… 45%")
        self.assertTrue(self.w.upd_btn.disabled and self.w.upd_bar.visible)
        self.assertAlmostEqual(self.w.upd_bar.value, 0.45)
        self.assertTrue(self.w.upd_check.disabled)
        n = len(self.ctl.calls)
        self.click(self.w.upd_btn)                             # disabled: no second install
        self.assertEqual(len(self.ctl.calls), n)
        self.ctl.set_update(state="installing")
        self.assertEqual(self.w.upd_prog.text, "Installing… Desk Cat will restart")
        self.assertEqual(self.w.upd_bar.value, 1.0)

    def test_check_error_offers_try_again(self):
        self.ctl.set_update(state="error", error="URLError: timed out")
        self.assertIn("internet", self.w.upd_status.text)
        self.assertEqual(self.w.upd_check.text, "Try again")
        self.click(self.w.upd_check)
        self.assertEqual(self.ctl.calls[-1], ("check_updates_now",))

    def test_install_error_offers_try_again_on_update_button(self):
        self.ctl.set_update(**dict(AVAILABLE, state="error", error="sha256 mismatch"))
        self.assertEqual(self.w.upd_btn.text, "Try again")
        self.assertIn("damaged", self.w.upd_prog.text)
        self.assertFalse(self.w.upd_btn.disabled)

    def test_source_mode_hides_update_now(self):
        self.ctl.set_update(**dict(AVAILABLE, supported=False))
        self.assertEqual(self.w.upd_status.text, "Desk Cat 1.2.0 is available")
        self.assertIn("git pull", self.w.upd_source.text)
        self.ctl.set_update(state="none", latest=None, supported=False)
        self.assertIn("git pull", self.w.upd_status.text)
        self.assertFalse(self.w.upd_source.visible)
        self.ctl.set_update(**dict(AVAILABLE, supported=False))
        self.assertFalse(self.w.upd_btn.visible)
        self.assertTrue(self.w.upd_source.visible and self.w.upd_notes.visible)

    def test_wheel_is_bound_on_the_canvas(self):
        self.assertTrue(self.w.canvas.bind("<MouseWheel>"))

    def test_auto_toggle(self):
        self.assertTrue(self.w.upd_auto.value)
        self.click(self.w.upd_auto)
        self.assertEqual(self.ctl.calls[-1], ("set_settings", {"update_check": False}))
        self.assertFalse(self.w.upd_auto.value)

    def test_alias_and_close_unsubscribes(self):
        self.w.set_page("behave")
        self.assertEqual(self.w.page, "behaviour")
        self.w.close()
        self.assertEqual(self.ctl.subs, [])


class NoUpdaterTests(unittest.TestCase):
    def test_controller_without_updater(self):
        inner = FakeController()

        class Old:
            def __getattr__(self, name):
                if name in ("update_info", "check_updates_now", "install_update"):
                    raise AttributeError(name)
                return getattr(inner, name)
        root = tk.Tk()
        try:
            w = US.SettingsWindow(root, Old(), scale=1.0, page="updates")
            self.assertIn("aren't available", w.upd_status.text)
            self.assertTrue(w.upd_check.disabled)
            self.assertFalse(w.nav["updates"].badge)
            w._check_clicked()
            w._install_clicked()
            w.close()
        finally:
            root.destroy()


class PopupUpdateItemTests(unittest.TestCase):
    def test_item_only_when_available(self):
        ctl = FakeController()
        self.assertFalse(any("Update" in i.label for i in P.app_menu_items(ctl)))
        ctl.set_update(**AVAILABLE)
        items = P.app_menu_items(ctl)
        first = [i for i in items if i.selectable][0]
        self.assertEqual(first.label, "Update available — v1.2.0")
        self.assertTrue(first.accent)
        first.action()
        self.assertEqual(ctl.calls[-1], ("open_settings", "updates"))

    def test_old_controller_without_update_info(self):
        inner = FakeController()

        class Old:
            def __getattr__(self, name):
                if name == "update_info":
                    raise AttributeError(name)
                return getattr(inner, name)
        self.assertEqual([i.label for i in P.app_menu_items(Old()) if i.selectable][0], "Open settings…")

    def test_render_with_update_item(self):
        ctl = FakeController()
        ctl.set_update(**AVAILABLE)
        img = P.render(P.app_menu_items(ctl), T.Theme(1.25))
        self.assertGreater(img.height, P.render(P.app_menu_items(FakeController()), T.Theme(1.25)).height)


if __name__ == "__main__":
    unittest.main()
