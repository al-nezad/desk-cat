"""Unit tests for the control-center widgets, host routing, popup-menu logic and settings-window wiring.

Run from the repo root: python -m unittest discover -s tests -t .   No window is ever shown: widget tests use
MemorySurface; the SettingsWindow tests keep their Toplevel withdrawn (tests.helpers also withdraws every Tk window).
"""
import time
import tkinter as tk
import unittest

from tests import helpers  # noqa: F401  (isolation first)
from tests.test_ui_fakes import FakeController

import catart
from deskcat import config
from deskcat import ui_popup_menu as P
from deskcat import ui_settings as US
from deskcat import ui_theme as T
from deskcat import ui_widgets as W


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def host(scale=1.0):
    clock = Clock()
    return W.Host(W.MemorySurface(), T.Theme(scale), clock=clock), clock


class ThemeTests(unittest.TestCase):
    def test_bundled_fonts_load(self):
        for w in (600, 700, 800):
            self.assertIn("Nunito", T.font(w, 14).getname()[0])
        self.assertEqual(T.font_problems, [])
        self.assertTrue(T.asset_path("fonts", "LICENSE-OFL.txt").endswith("LICENSE-OFL.txt"))

    def test_vocabulary_matches_app(self):
        self.assertEqual(set(T.COATS), set(catart.COATS))
        self.assertEqual(set(T.COATS), set(config.COAT_NAMES))
        self.assertEqual(set(T.DESKS), set(catart.DESKS))
        for k, (case, key, acc) in T.DESKS.items():
            d = catart.DESKS[k]
            self.assertEqual((case, key, acc), (d["case"], d["key"], d["acc"]))
        self.assertEqual(T.SIZES, config.SIZES)

    def test_icon_has_requested_size(self):
        self.assertEqual(T.Theme(1.25).icon("PawPrintIcon", 21, T.ACCENT).size, (26, 26))

    def test_fmt_seconds(self):
        self.assertEqual([T.fmt_seconds(v) for v in (15, 45, 60, 90, 300)],
                         ["15 s", "45 s", "1 min", "1 min 30 s", "5 min"])

    def test_wrap_breaks_long_paths(self):
        th = T.Theme(1.25)
        path = "C:/Users/someone/AppData/Local/Temp/deskcat_tests_abcdefgh/Roaming/DeskCat/settings.json".replace("/", chr(92))
        lines = th.wrap(path, 600, 12, 300)
        self.assertGreater(len(lines), 1)
        self.assertEqual("".join(lines), path)
        self.assertTrue(all(th.text_width(s, 600, 12) <= 300 for s in lines))

    def test_scale_and_wrap(self):
        th = T.Theme(1.25)
        self.assertEqual(th.S(770), 962)
        lines = th.wrap("Letters pop up above the paws. Hidden in password boxes.", 600, 12, 230)
        self.assertEqual(len(lines), 2)


class ToggleTests(unittest.TestCase):
    def test_click_flips_and_notifies_once(self):
        h, clock = host()
        seen = []
        t = h.add(W.Toggle(10, 10, False, on_change=seen.append))
        h.pointer_down(20, 20)
        h.pointer_up(20, 20)
        self.assertTrue(t.value)
        self.assertEqual(seen, [True])

    def test_release_outside_cancels(self):
        h, clock = host()
        seen = []
        t = h.add(W.Toggle(10, 10, False, on_change=seen.append))
        h.pointer_down(20, 20)
        h.pointer_up(200, 200)
        self.assertFalse(t.value)
        self.assertEqual(seen, [])

    def test_knob_animation_150ms(self):
        h, clock = host()
        t = h.add(W.Toggle(0, 0, False))
        t.set_value(True)
        self.assertAlmostEqual(t.knob(clock()), 0.0)
        self.assertAlmostEqual(t.knob(clock() + 0.075), 0.5, places=2)
        self.assertAlmostEqual(t.knob(clock() + 0.2), 1.0)
        self.assertTrue(t.animating(clock() + 0.1))
        self.assertFalse(t.animating(clock() + 0.2))
        t.set_value(False, animate=False)
        self.assertEqual(t.knob(clock()), 0.0)

    def test_keyboard_space(self):
        h, clock = host()
        t = h.add(W.Toggle(0, 0, False))
        h.key("Tab")
        self.assertIs(h.focused, t)
        h.key("space")
        self.assertTrue(t.value)


class SegmentedTests(unittest.TestCase):
    def test_widths_follow_text(self):
        s = W.Segmented(0, 0, list(T.SIZES), "Normal")
        self.assertEqual(len(s.seg_w), 4)
        self.assertGreater(s.seg_w[2], s.seg_w[3])          # "Normal" wider than "Big" (mockup 78 vs 52)
        self.assertEqual(s.h, 40)

    def test_click_selects_segment(self):
        h, clock = host()
        seen = []
        s = h.add(W.Segmented(0, 0, list(T.SIZES), "Normal", on_change=seen.append))
        x0, y0, x1, y1 = s.seg_rects()[3]
        h.pointer_down((x0 + x1) / 2, 20)
        h.pointer_up((x0 + x1) / 2, 20)
        self.assertEqual(s.value, "Big")
        self.assertEqual(seen, ["Big"])

    def test_press_one_release_other_does_nothing(self):
        h, clock = host()
        s = h.add(W.Segmented(0, 0, list(T.SIZES), "Normal"))
        r = s.seg_rects()
        h.pointer_down((r[0][0] + r[0][2]) / 2, 20)
        h.pointer_up((r[3][0] + r[3][2]) / 2, 20)
        self.assertEqual(s.value, "Normal")

    def test_arrow_keys_clamp(self):
        s = W.Segmented(0, 0, list(T.SIZES), "Mini")
        s.on_key("Left")
        self.assertEqual(s.value, "Mini")
        s.on_key("Right")
        self.assertEqual(s.value, "Small")
        for _ in range(5):
            s.on_key("Right")
        self.assertEqual(s.value, "Big")


class SliderTests(unittest.TestCase):
    def make(self, h, **kw):
        return h.add(W.Slider(0, 0, 284, 15, 300, 15, 45, **kw))

    def test_snap_and_clamp(self):
        h, _ = host()
        s = self.make(h)
        self.assertEqual(s.snap(52), 45)
        self.assertEqual(s.snap(53), 60)
        self.assertEqual(s.snap(-9), 15)
        self.assertEqual(s.snap(999), 300)
        self.assertEqual(s.value_at(0), 15)
        self.assertEqual(s.value_at(284), 300)

    def test_drag_captures_outside_and_commits_on_release(self):
        h, _ = host()
        live, commits = [], []
        s = self.make(h, on_change=live.append, on_commit=commits.append)
        h.pointer_down(8, 10)
        h.pointer_move(1000, 300)                           # far outside: still captured
        self.assertEqual(s.value, 300)
        self.assertEqual(commits, [])
        h.pointer_up(1000, 300)
        self.assertEqual(commits, [300])
        self.assertEqual(live[-1], 300)
        self.assertFalse(s.dragging)

    def test_keys(self):
        h, _ = host()
        s = self.make(h)
        s.on_key("Right")
        self.assertEqual(s.value, 60)
        s.on_key("Prior")
        self.assertEqual(s.value, 120)
        s.on_key("End")
        self.assertEqual(s.value, 300)
        s.on_key("Home")
        self.assertEqual(s.value, 15)
        self.assertFalse(s.on_key("a"))


class HostTests(unittest.TestCase):
    def test_hover_enter_leave(self):
        h, _ = host()
        b = h.add(W.Button(0, 0, "Done"))
        h.pointer_move(10, 10)
        self.assertTrue(b.hover)
        h.pointer_move(500, 500)
        self.assertFalse(b.hover)
        h.pointer_move(10, 10)
        h.pointer_leave()
        self.assertFalse(b.hover)

    def test_pointer_coords_are_scaled(self):
        h, _ = host(2.0)
        b = h.add(W.Button(100, 100, "x", w=10, h=10))
        h.pointer_move(205, 205)                            # physical px -> logical 102.5
        self.assertTrue(b.hover)

    def test_click_activates_only_inside(self):
        h, _ = host()
        hits = []
        h.add(W.Button(0, 0, "Done", lambda: hits.append(1)))
        h.pointer_down(10, 10)
        h.pointer_up(10, 10)
        h.pointer_down(10, 10)
        h.pointer_up(400, 10)
        self.assertEqual(hits, [1])

    def test_disabled_and_hidden_are_skipped(self):
        h, _ = host()
        hits = []
        a = h.add(W.Button(0, 0, "a", lambda: hits.append("a")))
        b = h.add(W.Button(0, 50, "b", lambda: hits.append("b")))
        c = h.add(W.Button(0, 100, "c", lambda: hits.append("c")))
        b.set_disabled(True)
        h.set_visible([c], False)
        self.assertEqual(h.focus_order(), [a])
        h.pointer_down(10, 60)
        h.pointer_up(10, 60)
        h.pointer_down(10, 110)
        h.pointer_up(10, 110)
        self.assertEqual(hits, [])

    def test_tab_order_and_rings(self):
        h, _ = host()
        a, b = h.add(W.Button(0, 0, "a")), h.add(W.Button(0, 50, "b"))
        h.key("Tab")
        self.assertIs(h.focused, a)
        self.assertTrue(a.ring)
        h.key("Tab")
        self.assertIs(h.focused, b)
        self.assertFalse(a.focus)
        h.key("Tab", shift=True)
        self.assertIs(h.focused, a)
        h.pointer_down(10, 60)                              # pointer focus: no ring
        self.assertIs(h.focused, b)
        self.assertFalse(b.ring)

    def test_escape_callback(self):
        h, _ = host()
        closed = []
        h.on_escape = lambda: closed.append(1)
        self.assertTrue(h.key("Escape"))
        self.assertEqual(closed, [1])

    def test_sprite_reused_when_state_unchanged(self):
        h, _ = host()
        b = h.add(W.Button(0, 0, "a"))
        first = b._sprite
        h.invalidate(b)
        self.assertIs(b._sprite, first)
        b.on_enter()
        self.assertIsNot(b._sprite, first)

    def test_title_bar_drag_moves_window(self):
        h, _ = host()
        pos = [100, 200]
        h.add(W.TitleBar(0, 0, 770, 44, "Desk Cat", get_pos=lambda: tuple(pos),
                         set_pos=lambda x, y: pos.__setitem__(slice(None), [x, y])))
        h.pointer_down(300, 20, 1300, 520)
        h.pointer_move(310, 25, 1350, 540)
        self.assertEqual(pos, [150, 220])
        h.pointer_up(310, 25, 1350, 540)
        h.pointer_move(310, 25, 1400, 600)                  # released: no more moves
        self.assertEqual(pos, [150, 220])

    def test_snapshot_matches_sprites(self):
        h, _ = host()
        b = h.add(W.Button(10, 10, "Done", primary=True))
        img = h.snapshot((240, 60))
        self.assertEqual(img.getpixel((20 + 3, 29)), T.rgb(T.ACCENT))   # inside the pill, left of the text


class SelectableTests(unittest.TestCase):
    def test_radio_group_arrows(self):
        h, _ = host()
        picked = []
        tiles = [h.add(W.CoatTile(i * 80, (i // 4) * 116, k, k, on_select=picked.append))
                 for i, k in enumerate(T.COATS)]
        W.RadioGroup(tiles, 4)
        h.set_focus(tiles[0])
        h.key("Right")
        h.key("Down")
        self.assertEqual(picked, ["gold", "mochi"])
        self.assertIs(h.focused, tiles[5])
        h.key("Up")
        h.key("Left")
        self.assertEqual(picked[-1], "pepper")
        h.set_focus(tiles[0])
        h.key("Left")                                       # edge: nothing happens
        self.assertEqual(picked[-1], "pepper")

    def test_tile_hover_lift(self):
        h, _ = host()
        t = h.add(W.CoatTile(0, 0, "pepper", "Black · green eyes"))
        h.pointer_move(5, 5)
        self.assertEqual(t.lift, -2)
        h.pointer_leave()
        self.assertEqual(t.lift, 0)

    def test_value_pill_right_anchor(self):
        p = W.ValuePill(498, 0, "45 s")
        right = p.x + p.w
        p.set_text("1 min 30 s")
        self.assertAlmostEqual(p.x + p.w, right)
        self.assertGreater(p.w, 45)


class PopupTests(unittest.TestCase):
    def items(self, ctl, hidden=False):
        ctl.hidden = hidden
        return P.app_menu_items(ctl)

    def test_items_follow_state(self):
        ctl = FakeController(paused=True)
        labels = [i.label for i in self.items(ctl) if i.kind == "item"]
        self.assertEqual(labels, ["Open settings…", "Hide cat", "Pause reactions", "Move to bottom-right", "Quit"])
        self.assertTrue(self.items(ctl)[4].checked)
        self.assertIn("Show cat", [i.label for i in self.items(ctl, hidden=True)])
        self.assertFalse(any("Ctrl" in i.label for i in self.items(ctl)))      # no hotkey hint

    def test_hide_label_without_tray(self):
        ctl = FakeController()
        ctl.tray = False
        labels = [i.label for i in self.items(ctl)]
        self.assertIn("Hide cat for 1 hour", labels)
        self.assertNotIn("Hide cat", labels)
        item = next(i for i in self.items(ctl) if i.label == "Hide cat for 1 hour")
        item.action()
        self.assertEqual(ctl.calls[-1], ("hide_for", None))       # the app turns this into a 1-hour hide
        self.assertIn("Show cat", [i.label for i in self.items(ctl, hidden=True)])

    def test_hide_label_with_old_controller(self):
        inner = FakeController()

        class Old:                                                # a controller without has_tray()
            def __getattr__(self, name):
                if name == "has_tray":
                    raise AttributeError(name)
                return getattr(inner, name)
        ctl = Old()
        self.assertFalse(hasattr(ctl, "has_tray"))
        self.assertIn("Hide cat", [i.label for i in P.app_menu_items(ctl)])

    def test_actions_call_controller(self):
        ctl = FakeController()
        items = self.items(ctl)
        for it in items:
            if it.selectable and it.label in ("Hide cat", "Pause reactions", "Move to bottom-right", "Quit"):
                it.action()
        items[2].action()                                            # Open settings… -> controller
        self.assertEqual([c[0] for c in ctl.calls], ["hide_for", "set_paused", "reset_position", "quit",
                                                     "open_settings"])
        self.assertEqual(ctl.calls[0], ("hide_for", None))  # tray hide is indefinite

    def test_layout_and_hit(self):
        ctl = FakeController()
        items = self.items(ctl)
        rows, h = P.layout(items)
        self.assertEqual(h, 6 + 36 * 6 + 9 * 2 + 6)
        self.assertIsNone(P.index_at(items, 50, 6 + 10))          # header row
        self.assertIsNone(P.index_at(items, 50, 6 + 36 + 4))      # separator
        self.assertEqual(P.index_at(items, 50, 6 + 36 + 9 + 10), 2)
        self.assertIsNone(P.index_at(items, 3, 6 + 36 + 9 + 10))  # left padding

    def test_step_skips_non_selectable(self):
        items = self.items(FakeController())
        self.assertEqual(P.step(items, None, 1), 2)
        self.assertEqual(P.step(items, 5, 1), 7)
        self.assertEqual(P.step(items, 7, 1), 2)                  # wraps over separators/header
        self.assertEqual(P.step(items, 2, -1), 7)

    def test_place_flips_into_work_area(self):
        work = (0, 0, 1920, 1032)
        self.assertEqual(P.place(100, 100, 300, 280, work), (100, 100))
        self.assertEqual(P.place(1900, 1030, 300, 280, work), (1600, 750))   # tray corner: up and left
        self.assertEqual(P.place(-50, -50, 300, 280, work), (0, 0))

    def test_render_size(self):
        img = P.render(self.items(FakeController()), T.Theme(1.25), hover=2)
        rows, h = P.layout(self.items(FakeController()))
        m = T.Theme(1.25).S(P.SHADOW_M)
        self.assertEqual(img.size, (T.Theme(1.25).S(P.WIDTH) + 2 * m, T.Theme(1.25).S(h) + 2 * m))
        self.assertEqual(img.getpixel((0, 0))[3], 0)            # transparent corner (layered window)


class SettingsWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        self.ctl = FakeController()
        self.closed = []
        self.w = US.SettingsWindow(self.root, self.ctl, scale=1.0, version="1.1.0",
                                   on_close=lambda: self.closed.append(1))
        self.h = self.w.host

    def tearDown(self):
        self.w.close()

    def click(self, x, y):
        self.h.pointer_down(x, y)
        self.h.pointer_up(x, y)

    def test_never_mapped(self):
        self.assertFalse(self.w.top.winfo_ismapped())

    def test_coat_size_desk_clicks_call_controller(self):
        t = self.w.tiles["calico"]
        self.click(t.x + 30, t.y + 30)
        s = self.w.size_seg.seg_rects()[3]
        self.click((s[0] + s[2]) / 2, 379)
        sw = self.w.swatches["pink"]
        self.click(sw.x + 20, sw.y + 15)
        self.assertEqual([c[1] for c in self.ctl.calls if c[0] == "set_settings"],
                         [{"coat": "calico"}, {"size": "Big"}, {"desk": "pink"}])
        self.assertTrue(self.w.tiles["calico"].selected and not self.w.tiles["pepper"].selected)

    def test_external_change_refreshes(self):
        self.ctl.set_settings(size="Mini", letters=False, nap_after=120)
        self.assertEqual(self.w.size_seg.value, "Mini")
        self.assertFalse(self.w.toggles["letters"].value)
        self.assertEqual(self.w.nap.value, 120)
        self.assertEqual(self.w.nap_pill.text, "2 min")

    def test_pages_and_tab_order(self):
        self.w.set_page("behave")
        order = self.h.focus_order()
        self.assertIn(self.w.nap, order)
        self.assertNotIn(self.w.tiles["pepper"], order)
        self.assertTrue(self.w.nav["behave"].selected and not self.w.nav["look"].selected)
        self.w.set_page("about")
        self.assertNotIn(self.w.nap, self.h.focus_order())

    def test_behaviour_toggles(self):
        self.w.set_page("behave")
        for key in ("green", "paused", "startup"):
            tg = self.w.toggles[key]
            self.click(tg.x + 20, tg.y + 12)
        self.assertTrue(self.ctl.cfg["green"] and self.ctl.cfg["paused"] and self.ctl.startup)
        self.assertTrue(self.w.pane.green)

    def test_nap_slider_live(self):
        self.w.set_page("behave")
        n = self.w.nap
        self.h.pointer_down(n.x + n.w - 1, n.y + 10)
        self.h.pointer_move(n.x + n.w + 80, n.y + 10)          # dragging past the end clamps
        self.h.pointer_up(n.x + n.w + 80, n.y + 10)
        self.assertEqual(self.ctl.cfg["nap_after"], 300)
        self.assertEqual(self.w.nap_pill.text, "5 min")

    def test_hide_button_toggles(self):
        b = self.w.hide_btn
        self.click(b.x + 50, b.y + 10)
        self.assertEqual(self.ctl.calls[-1], ("hide_for", 3600))
        self.assertEqual(b.text, "Show cat now")
        self.click(b.x + 50, b.y + 10)
        self.assertEqual(self.ctl.calls[-1], ("unhide",))
        self.assertEqual(b.text, "Hide cat for 1 hour")

    def test_escape_closes_and_ignores_later_notifications(self):
        self.h.key("Escape")
        self.assertEqual(self.closed, [1])
        self.assertFalse(self.w.alive)
        self.ctl.set_settings(size="Big")                            # contract subscribe() has no unsubscribe
        self.assertEqual(self.closed, [1])

    def test_save_warning_follows_last_save_ok(self):
        self.assertFalse(self.w.save_warn.visible)
        self.ctl.save_ok = False
        self.ctl.set_settings(coat="gold")                   # any notification refreshes the footer
        self.assertTrue(self.w.save_warn.visible)
        self.assertIn("couldn't be saved", self.w.save_warn.text)
        for page in US.PAGES:                                # shown on every page
            self.w.set_page(page)
            self.assertTrue(self.w.save_warn.visible)
        self.ctl.save_ok = True
        self.ctl.set_settings(coat="pepper")
        self.assertFalse(self.w.save_warn.visible)

    def test_snapshot_size(self):
        self.assertEqual(self.w.snapshot().size, (770, 564))

    def test_tiles_load_lazily_and_previews_use_mouse_flag(self):
        self.w.load_all_tiles()
        self.assertTrue(all(t.image is not None for t in self.w.tiles.values()))
        self.assertIsNotNone(self.w.pane.image)

    def test_prewarm_draws_hidden_pages(self):
        self.w.load_all_tiles()
        while self.h.prewarm_step(50):
            pass
        self.assertTrue(all(w._key is not None for w in self.h.widgets))

    def test_version_and_settings_path(self):
        self.assertEqual(self.w.version, "1.1.0")
        self.assertEqual(self.w.settings_path, config.CFG)
        self.assertTrue(US.app_version())

    def test_fit_scale(self):
        self.assertEqual(US.fit_scale(1.25, (0, 0, 1920, 1080)), 1.25)
        self.assertLess(US.fit_scale(1.5, (0, 0, 1280, 680)), 1.15)    # 564 * s + 40 <= 680

    def test_caption_shortens(self):
        th = T.Theme(1.0)
        self.assertLessEqual(th.text_width(US.caption_text(th, "Black · green eyes", "classic", "Normal", 214),
                                           600, 12), 206)

    def test_single_widget_redraw_is_cheap(self):
        th = T.Theme(1.25)
        widgets = [self.w.toggles["letters"], self.w.nav["look"], self.w.size_seg, self.w.hide_btn]
        for wd in widgets:
            wd.render(th, 0)                                 # warm fonts and icons
        t0 = time.perf_counter()
        n = 0
        for _ in range(10):
            for wd in widgets:
                wd.render(th, 0)
                n += 1
        ms = (time.perf_counter() - t0) * 1000 / n
        self.assertLess(ms, 3.0, f"{ms:.2f} ms per widget render")


if __name__ == "__main__":
    unittest.main()
