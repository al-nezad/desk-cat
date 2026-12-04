"""Styled popup menu (tray right-click and cat right-click) without a native modal menu loop.

``TrackPopupMenu`` / ``tk_popup`` run a modal loop on the Tk thread that can starve the cat's frame
clock (report 01, R3). This menu is a small per-pixel-alpha layered window (the same technique as the
cat window): the whole menu, with its 16 px rounded corners and soft shadow, is one Pillow image pushed
with ``UpdateLayeredWindow``. Tk events on the window drive hover and clicks; Esc, a click elsewhere
(focus loss), or picking an item closes it. Up/Down/Enter work from the keyboard.

The look follows the approved mockup (.menu): 236 px wide, padding 6, radius 16, cream #fffaf4,
rows 36 px with radius 10 and peach hover, 1 px separators inset 8, header row with the cat icon.
"""
import sys
import time
import tkinter as tk

from PIL import Image

from . import ui_theme as T
from . import win32

WIDTH, PAD, ROW_H, SEP_H, RADIUS = 236, 6, 36, 9, 16
SHADOW_M = 18                       # logical margin around the menu box for the shadow


class MenuItem:
    def __init__(self, label="", action=None, *, kind="item", checked=None, enabled=True, icon=None, accent=False):
        self.label, self.action, self.kind = label, action, kind
        self.checked, self.enabled, self.icon, self.accent = checked, enabled, icon, accent

    @property
    def selectable(self):
        return self.kind == "item" and self.enabled

    def __repr__(self):
        return f"MenuItem({self.label!r}, kind={self.kind!r}, checked={self.checked!r})"


def SEP():
    return MenuItem(kind="sep")


def app_menu_items(ctl, open_settings=None, *, header_icon=None):
    """The approved tray / cat right-click menu (no hotkey hint: no global hotkey by default)."""
    hidden = bool(ctl.is_hidden())
    # without a tray icon there is no "Show cat" later, so the app makes Hide a 1-hour hide (QA F2)
    hide_label = "Hide cat" if getattr(ctl, "has_tray", lambda: True)() else "Hide cat for 1 hour"
    open_settings = open_settings or ctl.open_settings
    info = getattr(ctl, "update_info", dict)() or {}
    update = []
    if info.get("state") == "available":
        latest = str(info.get("latest") or "").lstrip("vV")
        update = [MenuItem(f"Update available — v{latest}" if latest else "Update available",
                           lambda: ctl.open_settings(page="updates"), accent=True)]
    return [
        MenuItem("Desk Cat", kind="header", icon=header_icon),
        SEP(),
    ] + update + [
        MenuItem("Open settings…", open_settings),
        MenuItem("Show cat", ctl.unhide) if hidden else MenuItem(hide_label, lambda: ctl.hide_for(None)),
        MenuItem("Pause reactions", lambda: ctl.set_paused(not ctl.is_paused()), checked=bool(ctl.is_paused())),
        MenuItem("Move to bottom-right", ctl.reset_position),
        SEP(),
        MenuItem("Quit", ctl.quit),
    ]


# ------------------------------------------------------------------ pure layout (unit-tested)
def layout(items):
    """Row rects in logical px relative to the menu box: list of (item, (x0, y0, x1, y1)); and box height."""
    rows, y = [], PAD
    for it in items:
        h = SEP_H if it.kind == "sep" else ROW_H
        rows.append((it, (PAD, y, WIDTH - PAD, y + h)))
        y += h
    return rows, y + PAD


def index_at(items, lx, ly):
    """Selectable item index under logical point (relative to the menu box), else None."""
    rows, _ = layout(items)
    for i, (it, (x0, y0, x1, y1)) in enumerate(rows):
        if it.selectable and x0 <= lx < x1 and y0 <= ly < y1:
            return i
    return None


def step(items, current, d):
    """Next selectable index from ``current`` in direction d (+1/-1), wrapping."""
    n = len(items)
    sel = [i for i, it in enumerate(items) if it.selectable]
    if not sel:
        return None
    if current is None:
        return sel[0] if d > 0 else sel[-1]
    i = current
    for _ in range(n):
        i = (i + d) % n
        if items[i].selectable:
            return i
    return current


def place(ax, ay, w, h, work):
    """Top-left for a w x h popup anchored at (ax, ay): below-right of the point when it fits, else flipped
    up and/or left, then clamped into the work area (all physical px)."""
    L, Tp, R, B = work
    x = ax if ax + w <= R else ax - w
    y = ay if ay + h <= B else ay - h
    return max(L, min(x, R - w)), max(Tp, min(y, B - h))


def render(items, theme, hover=None):
    """The whole menu as one RGBA image (shadow margin included)."""
    S = theme.S
    rows, box_h = layout(items)
    m = S(SHADOW_M)
    img = Image.new("RGBA", (S(WIDTH) + 2 * m, S(box_h) + 2 * m), (0, 0, 0, 0))
    box = (m, m, m + S(WIDTH), m + S(box_h))
    T.shadow(img, box, S(RADIUS), "#2d3a4a", 0.20, S(16), dy=S(6))
    T.rrect(img, box, S(RADIUS), fill=T.WIN)
    for i, (it, (x0, y0, x1, y1)) in enumerate(rows):
        rx0, ry0, rx1, ry1 = m + S(x0), m + S(y0), m + S(x1), m + S(y1)
        if it.kind == "sep":
            cy = (ry0 + ry1) // 2
            img.paste(T.rgb(T.LINE), (rx0 + S(8), cy, rx1 - S(8), cy + max(1, S(1))))
            continue
        cy = (ry0 + ry1) / 2
        if it.kind == "header":
            x = rx0 + S(12)
            if it.icon is not None:
                ic = T.contain(it.icon.convert("RGBA"), S(20), S(20))
            else:
                ic = theme.icon("CatIcon", 20, T.ACCENT)
            img.alpha_composite(ic, (x, int(cy - ic.height / 2)))
            T.text(img, (x + S(28), cy), it.label, theme.font(800, 14), T.TEXT, "lm")
            continue
        hot = i == hover and it.selectable
        if hot:
            T.rrect(img, (rx0, ry0, rx1, ry1), S(10), fill=T.ACCENT_SOFT)
        fg = T.ACCENT_TEXT if (hot or it.accent) else (T.TEXT if it.enabled else T.MUTED)
        T.text(img, (rx0 + S(12), cy), it.label, theme.font(700 if it.accent else 600, 14), fg, "lm")
        if it.accent:                                       # orange dot, like the sidebar badge
            T.circle(img, rx1 - S(20), cy, S(4), T.ACCENT)
        if it.checked:
            cx = rx1 - S(20)
            T.stroke(img, [(cx - S(5), cy), (cx - S(1.5), cy + S(3.5)), (cx + S(5), cy - S(4))],
                     T.ACCENT_TEXT if hot else T.ACCENT, max(1.0, 1.8 * theme.scale))
    return img


# ------------------------------------------------------------------ the window
class PopupMenu:
    """``PopupMenu(root, items).open_at(x, y)``; screen coordinates in physical px."""

    def __init__(self, root, items, *, on_close=None, scale=None):
        self.root, self.items, self.on_close, self.fixed_scale = root, items, on_close, scale
        self.top = self.win = None
        self.hover = None
        self.opened_at = 0.0
        self._poll_job = None

    def open_at(self, x, y):
        work, dpi = win32.monitor_at(x, y)
        self.theme = T.Theme(self.fixed_scale or dpi / 96)
        self.img = render(self.items, self.theme, None)
        m = self.theme.S(SHADOW_M)
        w, h = self.img.size
        bx, by = place(x, y, w - 2 * m, h - 2 * m, work)
        self.origin = (bx - m, by - m)
        self.top = tk.Toplevel(self.root)
        self.top.withdraw()
        self.top.overrideredirect(True)
        self.top.geometry(f"1x1+{self.origin[0]}+{self.origin[1]}")
        self.top.update_idletasks()
        self.hwnd = win32.hwnd_of(self.top)
        win32.set_ex_style(self.hwnd, add=win32.WS_EX_LAYERED | win32.WS_EX_TOOLWINDOW | win32.WS_EX_TOPMOST,
                           remove=win32.WS_EX_APPWINDOW)
        self.win = win32.LayeredWindow(self.hwnd)
        self.top.deiconify()
        win32.reassert_topmost([self.hwnd])          # the WS_EX_TOPMOST bit alone is ignored: above the cat
        self.win.show(self.img, *self.origin)
        for seq, fn in (("<Motion>", self._motion), ("<Leave>", self._leave), ("<ButtonRelease-1>", self._click),
                        ("<ButtonRelease-3>", self._click), ("<Key>", self._key), ("<FocusOut>", self._focus_out)):
            self.top.bind(seq, fn)
        win32.foreground(self.hwnd)
        self.top.focus_force()
        self.opened_at = time.perf_counter()
        self._poll_job = self.top.after(150, self._poll)
        return self

    @property
    def is_open(self):
        return self.top is not None

    def _redraw(self):
        if self.top is not None:
            self.img = render(self.items, self.theme, self.hover)
            self.win.show(self.img, *self.origin)

    def _logical(self, e):
        m = SHADOW_M
        return e.x / self.theme.scale - m, e.y / self.theme.scale - m

    def _set_hover(self, i):
        if i != self.hover:
            self.hover = i
            self._redraw()

    def _motion(self, e):
        self._set_hover(index_at(self.items, *self._logical(e)))

    def _leave(self, e):
        self._set_hover(None)

    def _click(self, e):
        i = index_at(self.items, *self._logical(e))
        if i is not None:
            self.choose(i)
        elif not (0 <= self._logical(e)[0] < WIDTH and 0 <= self._logical(e)[1] < layout(self.items)[1]):
            self.close()                                    # click on the shadow margin

    def _key(self, e):
        if e.keysym == "Escape":
            self.close()
        elif e.keysym in ("Down", "Up"):
            self._set_hover(step(self.items, self.hover, 1 if e.keysym == "Down" else -1))
        elif e.keysym in ("Return", "KP_Enter", "space") and self.hover is not None:
            self.choose(self.hover)

    def _focus_out(self, e):
        if time.perf_counter() - self.opened_at > 0.25:
            self.close()

    def _poll(self):
        """Belt and braces for focus loss: close when another window became foreground."""
        self._poll_job = None
        if self.top is None:
            return
        if time.perf_counter() - self.opened_at > 0.3 and win32.foreground_window() != self.hwnd:
            self.close()
            return
        win32.reassert_topmost([self.hwnd])          # the cat re-asserts topmost every 2 s; stay above it
        self._poll_job = self.top.after(150, self._poll)

    def choose(self, i):
        it = self.items[i]
        self.close()
        if it.selectable and it.action is not None:
            self.root.after(0, it.action)                   # run after the popup is gone (no re-entrancy)

    def close(self):
        if self.top is None:
            return
        top, self.top = self.top, None
        if self._poll_job is not None:
            try:
                top.after_cancel(self._poll_job)
            except tk.TclError:
                pass
        if self.win is not None:
            self.win.close()
        try:
            top.destroy()
        except tk.TclError:
            pass
        if self.on_close:
            self.on_close()


_current = None                        # at most one popup at a time (tray and cat right-click share it)


def show_app_menu(root, ctl, x, y, *, header_icon=None, open_settings=None):
    """Open the app menu at screen point (x, y), closing any popup already open. Returns the PopupMenu."""
    global _current
    close_app_menu()
    menu = PopupMenu(root, app_menu_items(ctl, open_settings, header_icon=header_icon), on_close=_forget)
    _current = menu
    try:
        return menu.open_at(x, y)
    except (OSError, tk.TclError) as ex:                   # caller falls back to the native menu
        print("popup menu failed:", type(ex).__name__, ex, file=sys.stderr)
        menu.close()
        _current = None
        return None


def close_app_menu():
    if _current is not None:
        _current.close()


def _forget():
    global _current
    _current = None
