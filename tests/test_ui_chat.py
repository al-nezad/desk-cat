"""AI chat UI: window placement, the chat window over a real headless app (nothing mapped, no real AI),
Settings → AI page buttons, double-click wiring, the cat typing while the AI answers, and the new settings."""
import time
import unittest

from tests import helpers
from deskcat import ai, behaviour, config, ui_chat, ui_settings
from deskcat import ui_theme as T
from deskcat import ui_widgets as W


class FakeRunner:
    reply = (0, "That's 360. Purr.", "")
    calls = []

    def __init__(self):
        pass

    def run(self, argv, stdin_text, **kw):
        FakeRunner.calls.append((argv, stdin_text))
        return FakeRunner.reply

    def kill(self):
        pass


def detect(p):
    st = {"claude": ai.READY, "ollama": ai.NOT_RUNNING}.get(p["id"], ai.MISSING)
    return dict(id=p["id"], name=p["name"], status=st, detail=st, model=None,
                path=r"C:\x\claude.exe" if p["id"] == "claude" else None)


def install_fake_assistant(app, provider=None):
    app.assistant = ai.Assistant(app._ai_changed_threadsafe, provider=provider, thread=False, detect=detect,
                                 runner_factory=FakeRunner)
    app._ai_changed_threadsafe = app._notify               # no root.after round trip in tests
    app.assistant.on_change = app._notify
    return app.assistant


def pump(app, n=5):
    for _ in range(n):
        app.root.update()


class Placement(unittest.TestCase):
    WORK = (0, 0, 1920, 1040)

    def test_above_the_cat(self):
        x, y, below, tail = ui_chat.place((1000, 800, 1000), (380, 372), self.WORK, 12)
        self.assertFalse(below)
        self.assertEqual(y + 372 + 12 + ui_chat.GAP, 800)
        self.assertEqual(x, 810)
        self.assertEqual(tail, 1000)

    def test_below_when_no_room_and_clamped(self):
        x, y, below, tail = ui_chat.place((30, 100, 300), (380, 372), self.WORK, 12)
        self.assertTrue(below)
        self.assertEqual(y, 300 + ui_chat.GAP + 12)
        self.assertEqual(x, ui_chat.EDGE)                    # kept on screen
        self.assertEqual(tail, x + 26)                       # tail stays on the window's edge
        x, y, below, tail = ui_chat.place((1915, 800, 1000), (380, 372), self.WORK, 12)
        self.assertEqual(x + 380, 1920 - ui_chat.EDGE)

    def test_emoji_dropped_for_display(self):
        self.assertEqual(ui_chat.displayable("Easy as batting a pencil off the desk! \U0001F43E"),
                         "Easy as batting a pencil off the desk!")
        self.assertEqual(ui_chat.displayable("Hi ❤️ there \U0001F468‍\U0001F4BB!"), "Hi there !")
        self.assertEqual(ui_chat.displayable("15% · 2,400 → 360 — ok"), "15% · 2,400 -> 360 — ok")

    def test_tail_image(self):
        down = ui_chat.tail_image(1.0, False, T.WIN, T.LINE)
        up = ui_chat.tail_image(1.5, True, T.SIDE, T.LINE)
        self.assertEqual(down.size, (ui_chat.TAIL_W, ui_chat.TAIL_H))
        self.assertEqual(up.size, (36, 18))
        self.assertGreater(down.getpixel((ui_chat.TAIL_W // 2, 2))[3], 200)      # filled near the top edge
        self.assertEqual(down.getpixel((0, ui_chat.TAIL_H - 1))[3], 0)            # point at the bottom


class ChatLogTests(unittest.TestCase):
    def test_bubbles_scroll_and_copy(self):
        h = W.Host(W.MemorySurface(), T.Theme(1.0))
        copied = []
        log = h.add(ui_chat.ChatLog(0, 0, 380, 262, on_copy=copied.append))
        msgs = []
        for i in range(12):
            msgs += [dict(role="user", text="question %d" % i), dict(role="assistant", text="answer %d " % i * 8)]
        log.set_messages(msgs, False)
        h.flush()
        self.assertGreater(log.max_scroll(), 0)
        self.assertEqual(log.scroll, log.max_scroll())        # sticks to the newest message
        log.scroll_by(-100)
        self.assertFalse(log.stick)
        log.set_messages(msgs + [dict(role="user", text="more")], False)
        h.flush()
        self.assertLess(log.scroll, log.max_scroll())         # scrolled up: stays where the user is
        log.on_key("End") or log.scroll_by(1e9)
        self.assertTrue(log.stick)
        h.flush()
        i, x0, y0, x1, y1 = log._chips[-1]
        cy = (y0 + y1) / 2 - log.scroll
        log.on_press((x0 + x1) / 2, cy, 0, 0)
        log.on_release((x0 + x1) / 2, cy, True)
        self.assertEqual(copied, [log.messages[i][1]])

    def test_errors_have_no_copy_chip_and_dots_animate(self):
        h = W.Host(W.MemorySurface(), T.Theme(1.0))
        log = h.add(ui_chat.ChatLog(0, 0, 380, 262))
        log.set_messages([dict(role="user", text="hi"), dict(role="assistant", text="nope", error=True)], True)
        h.flush()
        self.assertEqual(log._chips, [])
        self.assertTrue(log.animating(0))
        self.assertNotEqual(log.content_key(0.0), log.content_key(0.4))   # the dots move


class ChatWindowTests(unittest.TestCase):
    def test_flow_over_real_app(self):
        FakeRunner.calls = []
        with helpers.headless_app() as app, helpers.unmapped():
            a = install_fake_assistant(app)
            app.open_chat()
            c = app.chat_win
            self.assertTrue(c.alive)
            self.assertEqual(c.header.name, "Desk Cat")                 # nothing connected yet
            self.assertTrue(c.connect_btn.visible)
            self.assertTrue(a.scanned)                                  # opening the chat looked for AI apps
            self.assertTrue(app.ai_action("claude"))                    # Connect
            self.assertEqual(app.cfg["ai_provider"], "claude")
            self.assertEqual(c.header.name, "Claude Code")
            self.assertFalse(c.connect_btn.visible)
            c._clear_placeholder()
            c.entry.insert(0, "what's 15% of 2400?")
            c.send()
            msgs = a.snapshot()["messages"]
            self.assertEqual([m["role"] for m in msgs], ["user", "assistant"])
            self.assertEqual(c.text(), "")                               # box cleared, placeholder back
            self.assertTrue(c._placeholder)
            self.assertEqual(len(c.log.messages), 2)
            self.assertIn("what's 15% of 2400?", FakeRunner.calls[-1][1])
            c.new_chat()
            self.assertEqual(a.snapshot()["messages"], [])
            app.on_double_click(None)                                   # double-click again closes it
            self.assertIsNone(app.chat_win)
            self.assertFalse(c.alive)
            app.on_double_click(None)
            self.assertTrue(app.chat_win.alive)
            app.hide_for(None)                                          # hiding the cat closes the chat
            self.assertIsNone(app.chat_win)

    def test_placeholder_is_never_sent(self):
        with helpers.headless_app() as app, helpers.unmapped():
            a = install_fake_assistant(app, provider="claude")
            app.open_chat()
            c = app.chat_win
            self.assertTrue(c._placeholder)
            self.assertEqual(c.text(), "")
            c.send()
            self.assertEqual(a.snapshot()["messages"], [])

    def test_follows_the_cat(self):
        with helpers.headless_app() as app, helpers.unmapped():
            install_fake_assistant(app)
            app.open_chat()
            c = app.chat_win
            hx, top, _ = app.chat_anchor()
            work, _ = __import__("deskcat").win32.monitor_at(int(hx), int(top))
            S = c.theme.S
            x, y, _, _ = ui_chat.place(app.chat_anchor(), (S(ui_chat.WIN_W), S(ui_chat.WIN_H)), work, S(ui_chat.TAIL_H))
            c.top.update_idletasks()
            self.assertEqual(c.top.geometry().split("+", 1)[1], "%d+%d" % (x, y))
            app.close_chat()


class SettingsAIPage(unittest.TestCase):
    def test_rows_and_buttons(self):
        with helpers.headless_app() as app, helpers.unmapped():
            a = install_fake_assistant(app)
            w = ui_settings.SettingsWindow(app.root, app, page="ai", scale=1.0)
            self.assertTrue(a.scanned)                                  # opening the page scanned
            self.assertEqual(w.ai_btns["claude"].text, "Connect")
            self.assertTrue(w.ai_btns["claude"].visible)
            self.assertEqual(w.ai_btns["ollama"].text, "Open it")
            self.assertEqual(w.ai_btns["jan"].text, "Get it")
            w.ai_btns["claude"].activate()
            self.assertEqual(a.connected, "claude")
            self.assertTrue(w.ai_rows["claude"].connected)
            self.assertFalse(w.ai_btns["claude"].visible)               # the green pill replaces the button
            w.ai_voice.set_value(False, notify=True)
            self.assertFalse(app.cfg["ai_cat_voice"])
            self.assertFalse(a.cat_voice)
            w.close()

    def test_unsupported_has_no_button(self):
        with helpers.headless_app() as app, helpers.unmapped():
            a = install_fake_assistant(app)
            a._detect = lambda p: dict(id=p["id"], name=p["name"], status=ai.UNSUPPORTED, detail="x", model=None,
                                       path=None)
            w = ui_settings.SettingsWindow(app.root, app, page="ai", scale=1.0)
            self.assertFalse(any(b.visible for b in w.ai_btns.values()))
            self.assertFalse(app.ai_action("codex"))
            w.close()


class CatTypesWhileThinking(unittest.TestCase):
    def test_taps_without_letters(self):
        with helpers.headless_app() as app:
            install_fake_assistant(app, provider="claude")
            app.assistant.state = "thinking"
            now = time.perf_counter()
            for k in range(30):
                app.poll(now + k / 60)
            self.assertGreaterEqual(len(app.taps), 3)
            self.assertTrue(all(t[2] is None for t in app.taps))        # paws only, never a letter
            self.assertEqual({t[1] for t in app.taps}, {0, 1})          # both paws
            app.assistant.state = "idle"

    def test_quiet_when_paused_or_hidden(self):
        with helpers.headless_app() as app:
            app.taps = []
            app.paused = True
            self.assertFalse(behaviour.ai_typing(app, 100.0))
            app.paused = False
            app.hidden_until = 1e18
            self.assertFalse(behaviour.ai_typing(app, 100.0))
            app.hidden_until = None
            self.assertTrue(behaviour.ai_typing(app, 100.0))
            self.assertFalse(behaviour.ai_typing(app, 100.01))          # rhythm: not every tick


class Settings(unittest.TestCase):
    def test_ai_keys_validated(self):
        cfg, problems = config.validate_cfg({"ai_provider": "claude", "ai_cat_voice": False})
        self.assertEqual((cfg["ai_provider"], cfg["ai_cat_voice"]), ("claude", False))
        cfg, problems = config.validate_cfg({"ai_provider": "evil", "ai_cat_voice": "yes"})
        self.assertEqual((cfg["ai_provider"], cfg["ai_cat_voice"]), ("", True))
        self.assertEqual(len(problems), 2)
        cfg, _ = config.validate_cfg({})
        self.assertEqual((cfg["ai_provider"], cfg["ai_cat_voice"]), ("", True))


if __name__ == "__main__":
    unittest.main()
