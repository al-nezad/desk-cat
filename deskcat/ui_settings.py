"""Desk Cat settings window ("control center"): Look / Behaviour / About, styled like the approved mockup.

Wired only to the controller protocol (lead's contracts.AppController subset):
    settings() -> Mapping, set_settings(**changes), subscribe(fn), startup_enabled(), set_startup(on) -> bool,
    reset_position(), preview(coat, desk, size) -> PIL.Image, hide_for(seconds | None), unhide(),
    set_paused(bool), is_paused(), call_soon(fn), quit()
Everything runs on the Tk thread. Changes apply live; "Done" (or Esc, or the close button) only closes.

Window: borderless Toplevel with a canvas-drawn 44 px title bar (drag = plain geometry moves, no native
modal move loop), WS_EX_APPWINDOW for a taskbar button, Windows 11 DWM rounded corners (square on
Win10). Size 770x564 logical px, scaled by the monitor DPI and shrunk to fit the work area.
"""
import datetime
import os
import sys
import tkinter as tk

from PIL import ImageTk

from . import config as _config
from . import ui_theme as T
from . import ui_widgets as W
from . import win32
from .paths import APP_DIR

PAGES = ("look", "behaviour", "ai", "updates", "about")
PAGE_ALIASES = {"behave": "behaviour", "update": "updates", "chat": "ai"}
X0, Y0 = T.SIDEBAR_W + 22, T.TITLE_H + 16          # main area origin (mockup: main padding 16/22)
LEFT_W, RIGHT_X, RIGHT_W = 312, 534, 214
HIDE_SECONDS = 3600
SOURCE_NOTE = "You're running Desk Cat from source — update with git pull."
SAVE_WARNING = "Settings couldn't be saved — check the settings folder."
BACKENDS = {"poll": "Polling", "polling": "Polling", "raw": "Raw Input", "rawinput": "Raw Input"}
PRIVACY = ("Keys are only used to move the paws and show the letter for under a second. Nothing is "
           "logged, stored or sent. Desk Cat goes online only to check GitHub for updates, and the chat sends "
           "what you type in it only to the AI app you connect.")
AI_NOTE = ("Chats aren't saved. What you type in the chat goes only to the AI you connect: Claude Code sends it "
           "to Anthropic with your sign-in; Ollama, LM Studio and Jan keep it on this PC.")
AI_ACTIONS = {"ready": "Connect", "signin": "Sign in", "not_running": "Open it", "missing": "Get it"}
AI_ROW_H = 44


class SettingsWindow:
    def __init__(self, root, ctl, *, scale=None, page="look", on_close=None, version=None, settings_path=None,
                 head_icon=None):
        """head_icon: optional callable(px) -> RGBA cat head (Graphics' previews.tray_icon for the current coat);
        without it the title bar shows the Hugeicons cat outline."""
        self.root, self.ctl, self.on_close, self.head_icon = root, ctl, on_close, head_icon
        self.version = version or app_version()
        self.settings_path = settings_path or _config.CFG
        self.top = tk.Toplevel(root)
        self.top.withdraw()
        self.top.title("Desk Cat")
        self.top.overrideredirect(True)
        self.alive, self.shown = True, False
        self.scale = scale or self._auto_scale()
        self.theme = T.Theme(self.scale)
        S = self.theme.S
        self.canvas = tk.Canvas(self.top, width=S(T.WIN_W), height=S(T.WIN_H), bg=T.WIN, highlightthickness=0,
                                bd=0, takefocus=1)
        self.canvas.pack()
        self.host = W.Host(W.CanvasSurface(self.canvas), self.theme, after=self.top.after)
        self.host.on_escape = self.close
        self.pages = {p: [] for p in PAGES}
        self.page = None
        page = PAGE_ALIASES.get(page, page)
        self._first_page = page if page in PAGES else "look"
        self._cond = {}                                     # widget -> shown? (state-dependent, inside a page)
        self._tile_queue, self._tile_job = [], None
        self._build()
        self._bind()
        unsub = ctl.subscribe(self._on_settings)
        self._unsub = unsub if callable(unsub) else None
        self.refresh()
        self.set_page(page)

    # ------------------------------------------------------------------ geometry / DPI
    def _auto_scale(self, at=None):
        x, y = at or self.root.winfo_pointerxy()
        work, dpi = win32.monitor_at(x, y)
        return fit_scale(dpi / 96, work)

    def _center(self):
        x, y = self.root.winfo_pointerxy()
        (L, Tp, R, B), _ = win32.monitor_at(x, y)
        S = self.theme.S
        return L + (R - L - S(T.WIN_W)) // 2, Tp + (B - Tp - S(T.WIN_H)) // 2

    def get_pos(self):
        return self.top.winfo_x(), self.top.winfo_y()

    def set_pos(self, x, y):
        self.top.geometry(f"+{int(x)}+{int(y)}")

    # ------------------------------------------------------------------ build
    def _add(self, w, *pages):
        self.host.add(w, visible=not pages or self._first_page in pages)
        for p in pages:
            self.pages[p].append(w)
        return w

    def _build(self):
        add, th = self._add, self.theme
        # chrome (all pages: no page list -> always visible)
        add(W.Panel(0, T.TITLE_H, T.SIDEBAR_W, T.WIN_H - T.TITLE_H, T.SIDE, radius=18, extend=(18, 0, 0, 18)))
        icon = self.head_icon(th.S(22)) if self.head_icon else None
        self.title = add(W.TitleBar(0, 0, T.WIN_W, T.TITLE_H, "Desk Cat", icon=icon, get_pos=self.get_pos,
                                    set_pos=self.set_pos))
        add(W.CircleButton(695, 7, "min", self.minimize))
        add(W.CircleButton(734, 7, "close", self.close))
        self.nav = {}
        for i, (p, icon, label) in enumerate((("look", "PaintBoardIcon", "Look"), ("behaviour", "PawPrintIcon", "Behaviour"),
                                              ("ai", "SparklesIcon", "AI"), ("updates", "Download04Icon", "Updates"),
                                              ("about", "InformationCircleIcon", "About"))):
            self.nav[p] = add(W.NavItem(12, 54 + 45 * i, icon, label, on_select=lambda w, p=p: self.set_page(p)))
        add(W.Label(24, T.WIN_H - 14 - 17.4, f"v{self.version}" if self.version[0].isdigit() else self.version,
                    size=12, color=T.MUTED, bg=T.SIDE))
        self._build_look()
        self._build_behaviour()
        self._build_preview_column()
        self._build_ai()
        self._build_updates()
        self._build_about()
        # footer on every page, shown only while the last settings save failed (QA F3)
        self.save_warn = add(W.Label(X0, T.WIN_H - 14 - 17.4, SAVE_WARNING, size=12, weight=700,
                                     color=T.ACCENT_TEXT, w=T.WIN_W - X0 - 22, line=17.4 / 12))

    def _h2(self, x, y, text, *pages):
        return self._add(W.Label(x, y, text, size=13, weight=800, line=19 / 13), *pages)

    def _build_look(self):
        add = self._add
        self._h2(X0, Y0, "Coat", "look")
        self.tiles = {}
        for i, (key, name) in enumerate(T.COATS.items()):
            r, c = divmod(i, 4)
            self.tiles[key] = add(W.CoatTile(round(X0 + c * 80.33), 88 + r * 116, key, name, on_select=self._pick_coat),
                                  "look")
        W.RadioGroup(list(self.tiles.values()), 4)
        self._h2(X0, 331, "Size", "look")
        self.size_seg = add(W.Segmented(X0, 359, list(T.SIZES), "Normal",
                                        on_change=lambda v: self.ctl.set_settings(size=v)), "look")
        self._h2(X0, 419, "Desk colours", "look")
        self.swatches = {}
        for i, (key, cols) in enumerate(T.DESKS.items()):
            self.swatches[key] = add(W.Swatch(X0 + 68 * i, 447, key, cols, on_select=self._pick_desk), "look")
        W.RadioGroup(list(self.swatches.values()), 4)

    def _row_heights(self, rows, text_w):
        out = []
        for title, help_ in rows:
            h = 14 * 1.45 + (len(self.theme.wrap(help_, 600, 12, text_w)) * 12 * 1.45 if help_ else 0)
            out.append(round(max(h, 24) + 22))
        return out

    def _build_behaviour(self):
        add = self._add
        self._h2(X0, Y0, "Behaviour", "behaviour")
        cx, cw = X0 + 14, LEFT_W - 28                       # card content box
        text_w = cw - 42 - 12
        rows = [("Show key letters", "Letters pop up above the paws. Hidden in password boxes."),
                ("Green screen", "For recording the cat in OBS or a video editor."),
                ("Start with Windows", ""),
                ("Pause reactions", "The cat ignores typing and the mouse. It still naps, and you can still drag it.")]
        heights = self._row_heights(rows, text_w) + [73]
        dividers, y = [], 2
        for h in heights[:-1]:
            y += h
            dividers.append(y)
        card_h = 2 + sum(heights) + 2
        add(W.Panel(X0, 88, LEFT_W, card_h, T.CARD, radius=14, dividers=dividers), "behaviour")
        self.toggles = {}
        y = 88 + 2
        for (title, help_), h, key in zip(rows, heights, ("letters", "green", "startup", "paused")):
            text_h = 14 * 1.45 + (len(self.theme.wrap(help_, 600, 12, text_w)) * 12 * 1.45 if help_ else 0)
            ty = y + (h - text_h) / 2
            add(W.Label(cx, ty, title, size=14, bg=T.CARD), "behaviour")
            if help_:
                add(W.Label(cx, ty + 14 * 1.45, help_, size=12, color=T.MUTED, bg=T.CARD, w=text_w, wrap=True), "behaviour")
            self.toggles[key] = add(W.Toggle(cx + cw - 42, y + (h - 24) / 2, False,
                                             on_change=lambda v, k=key: self._toggle(k, v)), "behaviour")
            y += h
        add(W.Label(cx, y + 11, "Nap after no input", size=14, bg=T.CARD), "behaviour")
        self.nap_pill = add(W.ValuePill(cx + cw, y + 11, "45 s"), "behaviour")
        self.nap = add(W.Slider(cx, y + 11 + 20 + 9, cw, T.NAP_MIN, T.NAP_MAX, T.NAP_STEP, 45,
                                on_change=self._nap_changed), "behaviour")

    def _build_preview_column(self):
        add, both = self._add, ("look", "behaviour")
        self._h2(RIGHT_X, Y0, "Preview", *both)
        self.pane = add(W.PreviewPane(RIGHT_X, 88, RIGHT_W, 252), *both)
        self.caption = add(W.Label(RIGHT_X, 349, "", size=12, color=T.MUTED, w=RIGHT_W, align="c", line=17 / 12), *both)
        add(W.Button(RIGHT_X, 380, "Move cat to bottom-right", self.ctl.reset_position), *both)
        self.hide_btn = add(W.Button(RIGHT_X, 426, "Hide cat for 1 hour", self._hide_clicked), *both)
        add(W.Button(RIGHT_X, 472, "Done", self.close, primary=True), *both)

    def _build_updates(self):
        """Updates page: version + status + check button, auto-check toggle; release notes, Update now, progress."""
        add, pg = self._add, "updates"
        full_w = T.WIN_W - X0 - 22
        cx, cw = X0 + 14, full_w - 28
        self._h2(X0, Y0, "Updates", pg)
        row1, row2 = 82, 47
        add(W.Panel(X0, 88, full_w, 2 + row1 + row2 + 2, T.CARD, radius=14, dividers=[2 + row1]), pg)
        text_w = cw - 180 - 16
        self.upd_title = add(W.Label(cx, 88 + 2 + 12, "Desk Cat", size=14, weight=800, bg=T.CARD, w=text_w), pg)
        self.upd_status = add(W.Label(cx, 88 + 2 + 12 + 20.3 + 2, "", size=12.5, bg=T.CARD, color=T.MUTED, w=text_w,
                                      wrap=True, rows=2, line=1.4), pg)
        self.upd_check = add(W.Button(X0 + full_w - 14 - 180, 88 + 2 + (row1 - 38) / 2, "Check for updates",
                                      self._check_clicked, w=180, soft=True, bg=T.CARD), pg)
        y2 = 88 + 2 + row1
        add(W.Label(cx, y2 + (row2 - 20.3) / 2, "Check for updates automatically", size=14, bg=T.CARD), pg)
        self.upd_auto = add(W.Toggle(cx + cw - 42, y2 + (row2 - 24) / 2, True,
                                     on_change=lambda v: self.ctl.set_settings(update_check=v)), pg)
        ny = 88 + 2 + row1 + row2 + 2 + 20
        self.upd_notes_h = add(W.Label(X0, ny, "What's new", size=13, weight=800, line=19 / 13, w=full_w), pg)
        self.upd_notes = add(W.NotesBox(X0, ny + 26, full_w, 150), pg)
        by = ny + 26 + 150 + 16
        self.upd_btn = add(W.Button(X0, by, "Update now", self._install_clicked, w=200, primary=True), pg)
        self.upd_prog = add(W.Label(X0 + 216, by + 1, "", size=12, color=T.MUTED, w=full_w - 216, line=17.4 / 12), pg)
        self.upd_bar = add(W.ProgressBar(X0 + 216, by + 24, full_w - 216), pg)
        self.upd_source = add(W.Label(X0, by + 10, SOURCE_NOTE, size=12.5, color=T.MUTED, w=full_w), pg)

    def _build_ai(self):
        """AI page: the AI apps found on this PC (connect / sign in / open / get), cat voice, privacy note."""
        from . import ai as _ai
        add, pg = self._add, "ai"
        full_w = T.WIN_W - X0 - 22
        cx, cw = X0 + 14, full_w - 28
        self._h2(X0, Y0, "Connect an AI", pg)
        add(W.Label(X0, Y0 + 23, "Double-click the cat to chat. Desk Cat uses an AI app on this PC.",
                    size=12, color=T.MUTED, w=full_w - 120, wrap=True), pg)
        self.ai_rescan_btn = add(W.Button(X0 + full_w - 108, Y0 - 3, "Rescan", self._ai_rescan, w=108, h=32,
                                          soft=True), pg)
        top = 112
        n = len(_ai.PROVIDERS)
        add(W.Panel(X0, top, full_w, 2 + n * AI_ROW_H + 2, T.CARD, radius=14,
                    dividers=[2 + AI_ROW_H * k for k in range(1, n)]), pg)
        self.ai_rows, self.ai_btns = {}, {}
        for k, p in enumerate(_ai.PROVIDERS):
            y = top + 2 + AI_ROW_H * k
            icon = "terminal" if p["kind"] == "cli" else "chip"
            self.ai_rows[p["id"]] = add(W.ProviderRow(cx, y + 3, cw, AI_ROW_H - 6, p["name"], icon), pg)
            self.ai_btns[p["id"]] = add(W.Button(cx + cw - 104, y + (AI_ROW_H - 30) / 2, "Connect",
                                                 lambda pid=p["id"]: self._ai_action(pid), w=104, h=30, soft=True,
                                                 bg=T.CARD), pg)
        y = top + 2 + n * AI_ROW_H + 2 + 14
        add(W.Panel(X0, y, full_w, 47, T.CARD, radius=14), pg)
        add(W.Label(cx, y + (47 - 20.3) / 2, "Answer like a cat", size=14, bg=T.CARD), pg)
        self.ai_voice = add(W.Toggle(cx + cw - 42, y + (47 - 24) / 2, True,
                                     on_change=lambda v: self.ctl.set_settings(ai_cat_voice=v)), pg)
        add(W.Label(X0, y + 47 + 12, AI_NOTE, size=12, color=T.MUTED, w=full_w, wrap=True), pg)

    def _ai_rescan(self):
        fn = getattr(self.ctl, "ai_rescan", None)
        if fn is not None:
            fn()

    def _ai_action(self, pid):
        fn = getattr(self.ctl, "ai_action", None)
        if fn is not None:
            fn(pid)

    def _refresh_ai(self):
        fn = getattr(self.ctl, "ai_info", None)
        if fn is None or not hasattr(self, "ai_rows"):
            return
        info = dict(fn() or {})
        scanning = info.get("scan") == "scanning"
        scanned = info.get("scanned", False)
        self.ai_rescan_btn.set_text("Looking…" if scanning else "Rescan")
        self.ai_rescan_btn.set_disabled(scanning)
        connected = info.get("connected")
        for p in info.get("providers") or ():
            pid = p.get("id")
            row, btn = self.ai_rows.get(pid), self.ai_btns.get(pid)
            if row is None:
                continue
            st = p.get("status")
            if not scanned:
                row.set("Looking…" if scanning else "", False)
                self._cond_visible(btn, False)
                continue
            is_on = pid == connected and st == "ready"
            detail = p.get("detail") or ""
            if pid == connected and st != "ready":
                detail = "Connected, but " + detail[:1].lower() + detail[1:] if detail else "Connected"
            row.set(detail, is_on)
            label = AI_ACTIONS.get(st)
            btn.set_text(label or "")
            self._cond_visible(btn, bool(label) and not is_on)
        cfg = self.ctl.settings()
        if not self.ai_voice.pressed:
            self.ai_voice.set_value(bool(cfg.get("ai_cat_voice", True)), animate=self.shown)

    def _cond_visible(self, widget, on):
        """Show/hide a widget inside a page depending on state; applied now if its page is showing."""
        self._cond[widget] = on
        if widget in self.pages.get(self.page, ()):
            self.host.set_visible([widget], on)

    def _check_clicked(self):
        fn = getattr(self.ctl, "check_updates_now", None)
        if fn is not None:
            fn()

    def _install_clicked(self):
        fn = getattr(self.ctl, "install_update", None)
        if fn is not None:
            fn()

    def _refresh_updates(self):
        fn = getattr(self.ctl, "update_info", None)          # a controller without an updater: page says so
        info = dict(fn() or {}) if fn is not None else {"state": "unavailable"}
        st = info.get("state") or "idle"
        current = clean_version(info.get("current")) or self.version
        latest = clean_version(info.get("latest"))
        supported = info.get("supported", True)
        self.nav["updates"].set_badge(st == "available")
        self.upd_title.set_text(f"Desk Cat {current}")
        status, color = update_status(info, current, latest)
        self.upd_status.set_text(status)
        self.upd_status.set_color(color)
        busy = st in ("checking", "downloading", "installing")
        self.upd_check.set_text("Checking…" if st == "checking" else
                                "Try again" if st == "error" and not latest else "Check for updates")
        self.upd_check.set_disabled(busy or st == "unavailable")
        auto = info.get("auto", self.ctl.settings().get("update_check", True))
        if not self.upd_auto.pressed:
            self.upd_auto.set_value(bool(auto), animate=self.shown)
        has_update = bool(latest) and st in ("available", "downloading", "installing", "error")
        self.upd_notes_h.set_text(f"What's new in Desk Cat {latest}" if latest else "What's new")
        self.upd_notes.set_text(info.get("notes") or "No release notes.")
        for w in (self.upd_notes_h, self.upd_notes):
            self._cond_visible(w, has_update)
        can_install = has_update and supported
        self.upd_btn.set_text({"downloading": "Updating…", "installing": "Installing…",
                               "error": "Try again"}.get(st, "Update now"))
        self.upd_btn.set_disabled(st in ("downloading", "installing"))
        self.upd_prog.set_text(progress_text(info))
        self.upd_prog.set_color(T.ACCENT_TEXT if st == "error" else T.MUTED)
        self.upd_bar.set_value(1.0 if st == "installing" else info.get("progress") or 0.0)
        self._cond_visible(self.upd_btn, can_install)
        self._cond_visible(self.upd_prog, can_install)
        self._cond_visible(self.upd_bar, can_install and st in ("downloading", "installing"))
        self._cond_visible(self.upd_source, has_update and not supported)

    def _build_about(self):
        add = self._add
        full_w = T.WIN_W - X0 - 22
        self._h2(X0, Y0, "About", "about")
        cx, cw = X0 + 14, full_w - 28
        y = 88 + 2
        blocks = []
        blocks.append(("Desk Cat", f"Version {self.version}. A small cat that types along with you."))
        blocks.append(("Privacy", PRIVACY))
        blocks.append(("Settings file", str(self.settings_path)))
        blocks.append(("Keyboard input", ""))                           # filled in refresh()
        blocks.append(("Credits", "Nunito font by the Nunito Project Authors (SIL Open Font License 1.1). "
                                  "Icons from the Hugeicons free set (MIT License)."))
        heights = [round(14 * 1.45 + max(1, len(self.theme.wrap(b or "x", 600, 12, cw))) * 12 * 1.45 + 22)
                   for _, b in blocks]
        dividers, acc = [], 2
        for h in heights[:-1]:
            acc += h
            dividers.append(acc)
        add(W.Panel(X0, 88, full_w, 2 + sum(heights) + 2, T.CARD, radius=14, dividers=dividers), "about")
        self.about_input = None
        for (title, body), h in zip(blocks, heights):
            add(W.Label(cx, y + 11, title, size=14, weight=800 if title == "Desk Cat" else 600, bg=T.CARD), "about")
            lab = add(W.Label(cx, y + 11 + 14 * 1.45, body or " ", size=12, color=T.MUTED, bg=T.CARD, w=cw, wrap=True),
                      "about")
            if title == "Keyboard input":
                self.about_input = lab
            y += h
        by = 88 + 2 + sum(heights) + 2 + 16
        add(W.Button(X0, by, "Font licence", lambda: self._open_asset("fonts", "LICENSE-OFL.txt"), w=150), "about")
        add(W.Button(X0 + 162, by, "Icon licence", lambda: self._open_asset("LICENSE-hugeicons.txt"), w=150), "about")
        add(W.Button(T.WIN_W - 22 - 150, by, "Quit Desk Cat", self.ctl.quit, w=150), "about")

    # ------------------------------------------------------------------ events
    def _bind(self):
        c, h = self.canvas, self.host
        c.bind("<Motion>", lambda e: h.pointer_move(e.x, e.y, e.x_root, e.y_root))
        c.bind("<B1-Motion>", lambda e: h.pointer_move(e.x, e.y, e.x_root, e.y_root))
        c.bind("<ButtonPress-1>", lambda e: (c.focus_set(), h.pointer_down(e.x, e.y, e.x_root, e.y_root)))
        c.bind("<ButtonRelease-1>", lambda e: h.pointer_up(e.x, e.y, e.x_root, e.y_root))
        c.bind("<Leave>", lambda e: h.pointer_leave())
        c.bind("<MouseWheel>", lambda e: h.wheel(e.x, e.y, e.delta))     # scrolls the release notes
        c.bind("<Key>", self._key)
        c.bind("<Tab>", self._key)
        c.bind("<Shift-Tab>", self._key)
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        self.top.bind("<Configure>", self._configured)

    def _configured(self, e):
        """Moved to a monitor with another DPI: re-render everything at the new scale."""
        if not self.shown or e.widget is not self.top:
            return
        work, _ = win32.monitor_at(self.top.winfo_rootx() + 10, self.top.winfo_rooty() + 10)
        s = fit_scale(win32.dpi_of(self.hwnd) / 96, work)
        if abs(s - self.scale) > 0.01:
            self.rescale(s)

    def rescale(self, scale):
        self.scale, self.theme = scale, T.Theme(scale)
        S = self.theme.S
        if self.head_icon:
            self.title.icon_img = self.head_icon(S(22))
        self.canvas.configure(width=S(T.WIN_W), height=S(T.WIN_H))
        self.host.set_theme(self.theme)

    def _key(self, e):
        return "break" if self.host.key(e.keysym, shift=bool(e.state & 1)) else None

    # ------------------------------------------------------------------ controller glue
    def _pick_coat(self, key):
        self.ctl.set_settings(coat=key)
        self.refresh()

    def _pick_desk(self, key):
        self.ctl.set_settings(desk=key)
        self.refresh()

    def _toggle(self, key, value):
        if key == "startup":
            ok = self.ctl.set_startup(value)
            if ok is False:                                  # could not change it: show the real state
                self.toggles["startup"].set_value(self.ctl.startup_enabled(), animate=False)
        elif key == "paused":
            self.ctl.set_paused(value)
        else:
            self.ctl.set_settings(**{key: value})
            if key == "green":
                self._update_preview()

    def _nap_changed(self, v):
        self.nap_pill.set_text(T.fmt_seconds(v))
        self.ctl.set_settings(nap_after=v)

    def _hide_clicked(self):
        if self.is_hidden():
            self.ctl.unhide()
        else:
            self.ctl.hide_for(HIDE_SECONDS)
        self.refresh()

    def is_hidden(self):
        return bool(self.ctl.is_hidden())

    def _open_asset(self, *parts):
        try:
            os.startfile(T.asset_path(*parts))
        except OSError:
            pass

    def _on_settings(self, *_):
        if self.alive:
            self.refresh()

    # ------------------------------------------------------------------ state -> widgets
    def refresh(self):
        cfg = self.ctl.settings()
        coat, desk, size = cfg.get("coat", "pepper"), cfg.get("desk", "classic"), cfg.get("size", "Normal")
        for k, t in self.tiles.items():
            t.set_selected(k == coat)
        for k, s in self.swatches.items():
            s.set_selected(k == desk)
        self.size_seg.set_value(size)
        self.toggles["letters"].set_value(cfg.get("letters", True), animate=self.shown)
        self.toggles["green"].set_value(cfg.get("green", False), animate=self.shown)
        self.toggles["paused"].set_value(self.ctl.is_paused(), animate=self.shown)
        if not self.toggles["startup"].pressed:
            self.toggles["startup"].set_value(self.ctl.startup_enabled(), animate=self.shown)
        if not self.nap.dragging:
            self.nap.set_value(cfg.get("nap_after", 45))
            self.nap_pill.set_text(T.fmt_seconds(self.nap.value))
        self.hide_btn.set_text("Show cat now" if self.is_hidden() else "Hide cat for 1 hour")
        self.host.set_visible([self.save_warn], not self.ctl.last_save_ok())
        self._refresh_updates()
        self._refresh_ai()
        if self.about_input is not None:
            self.about_input.set_text(f"{BACKENDS.get(cfg.get('input_backend', 'poll'), 'Polling')}. "
                                      "Only key up/down state is read; key presses are never recorded.")
        state = (coat, desk, size, bool(cfg.get("green", False)))
        if state != getattr(self, "_pv_state", None):
            if desk != getattr(self, "_tile_desk", None):
                self._tile_desk = desk
                self._queue_tiles(desk)
            self._pv_state = state
            self._update_preview()

    def _update_preview(self):
        cfg = self.ctl.settings()
        coat, desk, size = cfg.get("coat", "pepper"), cfg.get("desk", "classic"), cfg.get("size", "Normal")
        img = self.ctl.preview(coat, desk, size)
        self.pane.set_image(img, img.width * 0.82, bool(cfg.get("green", False)))
        self.caption.set_text(caption_text(self.theme, T.COATS.get(coat, coat), desk, size, RIGHT_W))

    def _queue_tiles(self, desk):
        """Tile previews are rendered one per Tk tick so the cat never misses a frame."""
        self._tile_queue = [(k, desk) for k in self.tiles]
        if self._tile_job is not None:                       # may be a pending prewarm step
            self.top.after_cancel(self._tile_job)
        self._tile_job = self.top.after(1, self._next_tile)

    def _next_tile(self):
        self._tile_job = None
        if not self._tile_queue or not self.alive:
            return
        key, desk = self._tile_queue.pop(0)
        self.tiles[key].set_image(self._tile_image(key, desk))
        if self._tile_queue:
            self._tile_job = self.top.after(1, self._next_tile)
        else:
            self._tile_job = self.top.after(20, self._prewarm)

    def _prewarm(self):
        """After the tiles: pre-draw the other pages a few ms per tick, so switching pages is instant."""
        self._tile_job = None
        if self.alive and self.host.prewarm_step(4.0):
            self._tile_job = self.top.after(20, self._prewarm)

    def _tile_image(self, key, desk):
        return self.ctl.preview(key, desk, "Normal", mouse=False)

    def load_all_tiles(self):
        """Synchronous variant for offscreen snapshots and tests."""
        while self._tile_queue:
            self._next_tile()

    # ------------------------------------------------------------------ pages, show, close
    def set_page(self, page):
        page = PAGE_ALIASES.get(page, page)
        if page not in self.pages:
            page = "look"
        self.page = page
        on = set(self.pages[page])
        paged = {w for ws in self.pages.values() for w in ws}
        self.host.set_visible([w for w in paged if w not in on], False)
        self.host.set_visible([w for w in self.pages[page] if self._cond.get(w, True)], True)
        self.host.set_visible([w for w in self.pages[page] if not self._cond.get(w, True)], False)
        for p, n in self.nav.items():
            n.set_selected(p == page)
        if page == "ai":
            fn = getattr(self.ctl, "ai_page_opened", None)    # look for AI apps (again) when the page opens
            if fn is not None:
                fn()

    def show(self, page=None):
        """Map the window (centred on the pointer's monitor), with the borderless chrome."""
        if page:
            self.set_page(page)
        if not self.shown:
            x, y = self._center()
            self.top.geometry(f"+{x}+{y}")
            self.top.update_idletasks()
            hwnd = win32.hwnd_of(self.top)
            win32.set_ex_style(hwnd, add=win32.WS_EX_APPWINDOW, remove=win32.WS_EX_TOOLWINDOW)
            sizes = (48, 32, 24, 16)                  # taskbar (big) and title/alt-tab (small) icons
            imgs = [self.head_icon(px) if self.head_icon else self.theme.icon("CatIcon", px, T.ACCENT)
                    for px in sizes]
            self._icons = [ImageTk.PhotoImage(im, master=self.top) for im in imgs]
            self._icon = self._icons[0]
            self.top.iconphoto(False, *self._icons)
            self.top.deiconify()
            win32.round_corners(hwnd)
            self.hwnd, self.shown = hwnd, True
        self.top.deiconify()
        self.top.lift()
        self.top.focus_force()
        self.canvas.focus_set()

    def minimize(self):
        if self.shown:
            win32.minimize(self.hwnd)

    def close(self):
        if not self.alive:
            return
        self.alive = False
        if self._unsub:
            self._unsub()
        if self._tile_job is not None:
            self.top.after_cancel(self._tile_job)
        self.top.destroy()
        if self.on_close:
            self.on_close()

    def snapshot(self):
        """What the canvas shows, composited from its own items (no screen capture, works withdrawn)."""
        S = self.theme.S
        return self.host.snapshot((S(T.WIN_W), S(T.WIN_H)), T.WIN)


def app_version():
    """deskcat.__version__ when the build sets it, else VERSION (MAJOR.MINOR) next to the app, else 'dev'."""
    pkg = sys.modules.get(__package__)
    v = getattr(pkg, "__version__", None)
    if v:
        return str(v)
    try:
        with open(os.path.join(APP_DIR, "VERSION"), encoding="utf-8") as f:
            return f.read().strip() or "dev"
    except OSError:
        return "dev"


def fit_scale(dpi_scale, work):
    """DPI scale, shrunk so the 770x564 window fits the work area with a 20 px border."""
    L, Tp, R, B = work
    return max(0.5, min(dpi_scale, (R - L - 40) / T.WIN_W, (B - Tp - 40) / T.WIN_H))


def caption_text(theme, coat_name, desk, size, width):
    """Preview caption, shortened step by step until it fits on one line (mockup: coat · desk · size)."""
    for t in (f"{coat_name} · {desk} desk · {size}", f"{coat_name} · {desk} · {size}", f"{coat_name} · {size}"):
        if theme.text_width(t, 600, 12) <= width - 8:
            return t
    return coat_name


def clean_version(v):
    """'v1.2.0' -> '1.2.0'; None/'' -> ''."""
    v = str(v or "").strip()
    return v[1:] if v[:1] in ("v", "V") and v[1:2].isdigit() else v


def fmt_checked(ts, now=None):
    """'14:05' today, 'yesterday', else '3 Dec'."""
    try:
        d = datetime.datetime.fromtimestamp(float(ts))
    except (TypeError, ValueError, OSError, OverflowError):
        return ""
    today = (now or datetime.datetime.now()).date()
    if d.date() == today:
        return d.strftime("%H:%M")
    if (today - d.date()).days == 1:
        return "yesterday"
    return f"{d.day} {d.strftime('%b')}"


def fmt_size(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return ""
    return f"{n / 1048576:.1f} MB" if n > 0 else ""


def friendly_error(info):
    """Plain words for the updater's error (its raw text is never shown)."""
    err = str(info.get("error") or "").lower()
    if info.get("latest"):
        if "sha" in err or "hash" in err or "verif" in err:
            return "The download was damaged, so nothing was installed. Please try again."
        if "space" in err or "disk" in err:
            return "There isn't enough free disk space for the update."
        return "The update couldn't be installed. Nothing was changed. Please try again."
    return "Couldn't check for updates. Check your internet connection and try again."


def update_status(info, current, latest):
    """(status line, colour) for the Updates page."""
    st = info.get("state") or "idle"
    if not info.get("supported", True) and st not in ("checking", "error", "available"):
        return SOURCE_NOTE, T.MUTED                       # with an update, the note sits where the button would
    if st == "unavailable":
        return "Updates aren't available in this version.", T.MUTED
    if st == "checking":
        return "Checking for updates…", T.MUTED
    if st == "none":
        when = fmt_checked(info.get("checked_at")) if info.get("checked_at") else ""
        return "You're up to date" + (f" · checked {when}" if when else ""), T.MUTED
    if st in ("available", "downloading", "installing"):
        return f"Desk Cat {latest} is available", T.ACCENT_TEXT
    if st == "error":                                    # with a known update the error shows by the button
        return (f"Desk Cat {latest} is available", T.ACCENT_TEXT) if latest else (friendly_error(info), T.ACCENT_TEXT)
    return "Desk Cat looks for a new version once a day." if info.get("auto", True) else \
        "Automatic checks are off.", T.MUTED


def progress_text(info):
    st = info.get("state")
    size = fmt_size(info.get("size"))
    if st == "available":
        return f"Download size {size}" if size else ""
    if st == "downloading":
        pct = int(round(100 * min(1.0, max(0.0, float(info.get("progress") or 0)))))
        return f"Downloading {size}… {pct}%" if size else f"Downloading… {pct}%"
    if st == "installing":
        return "Installing… Desk Cat will restart"
    if st == "error" and info.get("latest"):
        return friendly_error(info)
    return ""
