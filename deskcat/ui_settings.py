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
import os
import sys
import tkinter as tk

from PIL import ImageTk

from . import config as _config
from . import ui_theme as T
from . import ui_widgets as W
from . import win32
from .paths import APP_DIR

PAGES = ("look", "behave", "about")
X0, Y0 = T.SIDEBAR_W + 22, T.TITLE_H + 16          # main area origin (mockup: main padding 16/22)
LEFT_W, RIGHT_X, RIGHT_W = 312, 534, 214
HIDE_SECONDS = 3600
SAVE_WARNING = "Settings couldn't be saved — check the settings folder."
BACKENDS = {"poll": "Polling", "polling": "Polling", "raw": "Raw Input", "rawinput": "Raw Input"}
PRIVACY = ("Keys are only used to move the paws and show the letter for under a second. Nothing is "
           "logged, stored or sent, and Desk Cat has no network code.")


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
        self._first_page = page if page in PAGES else "look"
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
        for i, (p, icon, label) in enumerate((("look", "PaintBoardIcon", "Look"), ("behave", "PawPrintIcon", "Behaviour"),
                                              ("about", "InformationCircleIcon", "About"))):
            self.nav[p] = add(W.NavItem(12, 54 + 45 * i, icon, label, on_select=lambda w, p=p: self.set_page(p)))
        add(W.Label(24, T.WIN_H - 14 - 17.4, f"v{self.version}" if self.version[0].isdigit() else self.version,
                    size=12, color=T.MUTED, bg=T.SIDE))
        self._build_look()
        self._build_behaviour()
        self._build_preview_column()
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
        self._h2(X0, Y0, "Behaviour", "behave")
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
        add(W.Panel(X0, 88, LEFT_W, card_h, T.CARD, radius=14, dividers=dividers), "behave")
        self.toggles = {}
        y = 88 + 2
        for (title, help_), h, key in zip(rows, heights, ("letters", "green", "startup", "paused")):
            text_h = 14 * 1.45 + (len(self.theme.wrap(help_, 600, 12, text_w)) * 12 * 1.45 if help_ else 0)
            ty = y + (h - text_h) / 2
            add(W.Label(cx, ty, title, size=14, bg=T.CARD), "behave")
            if help_:
                add(W.Label(cx, ty + 14 * 1.45, help_, size=12, color=T.MUTED, bg=T.CARD, w=text_w, wrap=True), "behave")
            self.toggles[key] = add(W.Toggle(cx + cw - 42, y + (h - 24) / 2, False,
                                             on_change=lambda v, k=key: self._toggle(k, v)), "behave")
            y += h
        add(W.Label(cx, y + 11, "Nap after no input", size=14, bg=T.CARD), "behave")
        self.nap_pill = add(W.ValuePill(cx + cw, y + 11, "45 s"), "behave")
        self.nap = add(W.Slider(cx, y + 11 + 20 + 9, cw, T.NAP_MIN, T.NAP_MAX, T.NAP_STEP, 45,
                                on_change=self._nap_changed), "behave")

    def _build_preview_column(self):
        add, both = self._add, ("look", "behave")
        self._h2(RIGHT_X, Y0, "Preview", *both)
        self.pane = add(W.PreviewPane(RIGHT_X, 88, RIGHT_W, 252), *both)
        self.caption = add(W.Label(RIGHT_X, 349, "", size=12, color=T.MUTED, w=RIGHT_W, align="c", line=17 / 12), *both)
        add(W.Button(RIGHT_X, 380, "Move cat to bottom-right", self.ctl.reset_position), *both)
        self.hide_btn = add(W.Button(RIGHT_X, 426, "Hide cat for 1 hour", self._hide_clicked), *both)
        add(W.Button(RIGHT_X, 472, "Done", self.close, primary=True), *both)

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
        if page not in self.pages:
            page = "look"
        self.page = page
        on = set(self.pages[page])
        paged = {w for ws in self.pages.values() for w in ws}
        self.host.set_visible([w for w in paged if w not in on], False)
        self.host.set_visible(self.pages[page], True)
        for p, n in self.nav.items():
            n.set_selected(p == page)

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
            big = self.head_icon(32) if self.head_icon else self.theme.icon("CatIcon", 32, T.ACCENT)
            self._icon = ImageTk.PhotoImage(big, master=self.top)
            self.top.iconphoto(False, self._icon)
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
