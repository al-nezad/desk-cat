"""The chat window over the cat's head (double-click the cat): header with the connected AI, a scrolling
history, a text box and a send button. The cat itself never changes size; this is a separate window, with
a small speech-bubble tail (its own click-through layered window) pointing at the cat's head.

Wired only to the controller: ai_info(), ai_send(text), ai_new_chat(), open_settings(page), subscribe(fn).
Everything runs on the Tk thread. Drawing uses the same Pillow widgets as the settings window; the text box is
a real tk.Entry (typing, IME, paste and selection behave like any Windows text box).
"""
import tkinter as tk

from PIL import Image, ImageDraw

from . import ui_theme as T
from . import ui_widgets as W
from . import win32

WIN_W = 380
HEADER_H = 52
LOG_H = 262
INPUT_H = 58
WIN_H = HEADER_H + LOG_H + INPUT_H
TAIL_W, TAIL_H = 24, 12
GAP = 2                          # px between the tail tip and the cat
EDGE = 8                         # px kept free at the work-area edges
OK_GREEN = "#1e7a3f"
PLACEHOLDER = "Ask the cat anything"
COPIED_S = 1.5


# ------------------------------------------------------------------ pure helpers (unit-tested)
def displayable(text):
    """Text as the chat can draw it: Nunito has no emoji, so emoji, pictographs, variation selectors and
    zero-width joiners are dropped (shown as nothing instead of an empty box). Copy keeps the original."""
    out = []
    text = text.replace("→", "->").replace("←", "<-")             # Nunito has no arrows
    for ch in text:
        o = ord(ch)
        if o >= 0x1F000 or 0x2600 <= o <= 0x27BF or 0x2B00 <= o <= 0x2BFF or o in (0x200D, 0xFE0E, 0xFE0F) \
                or 0x1F1E6 <= o <= 0x1F1FF:
            continue
        out.append(ch)
    return "".join(out).replace("  ", " ").rstrip()


def place(anchor, size, work, tail_h):
    """Where the window goes. anchor = (head_x, cat_top, cat_bottom) screen px; size = (w, h) px of the window;
    work = (L, T, R, B). Returns (x, y, below, tail_x): above the cat when it fits, else below it."""
    hx, top, bottom = anchor
    w, h = size
    L, Tp, R, B = work
    x = int(round(min(max(hx - w / 2, L + EDGE), R - EDGE - w)))
    y = top - GAP - tail_h - h
    below = y < Tp + EDGE
    if below:
        y = min(bottom + GAP + tail_h, B - EDGE - h)
    tail_x = int(round(min(max(hx, x + 26), x + w - 26)))
    return x, int(y), below, tail_x


def tail_image(scale, below, fill, line):
    """Speech-bubble tail, anti-aliased. Points down (window above the cat) or up (window below it)."""
    ss = 4
    w, h = max(4, round(TAIL_W * scale)), max(3, round(TAIL_H * scale))
    big = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    if below:
        pts = [(0, h * ss), (w * ss / 2, 0), (w * ss, h * ss)]
    else:
        pts = [(0, 0), (w * ss / 2, h * ss), (w * ss, 0)]
    d.polygon(pts, fill=T.rgb(fill))
    lw = max(ss, round(1.5 * scale * ss))
    d.line([pts[0], pts[1], pts[2]], fill=T.rgb(line), width=lw, joint="curve")
    return big.reduce(ss)


# ------------------------------------------------------------------ widgets
class ChatHeader(W.Widget):
    """Icon tile, AI name and status line on the sidebar colour, with a divider under it."""
    interactive = focusable = False
    margin = 0

    def __init__(self, w, h):
        super().__init__(0, 0, w, h, bg=T.SIDE)
        self.name, self.status, self.status_color, self.icon = "Desk Cat", "", T.MUTED, "cat"

    def set(self, name, status, color, icon):
        if (name, status, color, icon) != (self.name, self.status, self.status_color, self.icon):
            self.name, self.status, self.status_color, self.icon = name, status, color, icon
            self.invalidate()

    def content_key(self, now):
        return (self.name, self.status, self.status_color, self.icon)

    def draw(self, img, th, box, now):
        S = th.S
        x0, y0, x1, y1 = box
        img.paste(T.rgb(T.LINE), (x0, y1 - max(1, S(1)), x1, y1))
        tile = (x0 + S(14), y0 + S(12), x0 + S(42), y0 + S(40))
        T.rrect(img, tile, S(9), fill=T.TILE_DARK)
        ic = th.icon(self.icon, 17, T.WHITE)
        T.paste_icon(img, ic, (tile[0] + tile[2] - ic.width) // 2, (tile[1] + tile[3] - ic.height) // 2)
        T.text(img, (x0 + S(52), y0 + S(23)), self.name, th.font(800, 14), T.TEXT, "ls")
        T.text(img, (x0 + S(52), y0 + S(39)), self.status, th.font(700, 11), self.status_color, "ls")


class ChatLog(W.Widget):
    """The conversation: user bubbles right (accent), the AI's left (white, with a Copy chip), errors in
    peach; three bouncing dots while the AI writes. Wheel / PageUp / PageDown scroll; new messages stick to
    the bottom."""
    focusable = False
    margin = 0
    PAD, SIZE, LINE, BPX, BPY, GAPY = 12, 13, 1.45, 11, 7, 8

    def __init__(self, x, y, w, h, *, on_copy=None, clock=None):
        super().__init__(x, y, w, h, bg=T.WIN)
        self.on_copy = on_copy
        self.messages = []
        self.thinking = False
        self.empty = ("", "")
        self.scroll = 0.0                     # logical px from the top of the content
        self.stick = True                     # follow the newest message
        self.copied = None                    # (message index, until)
        self._layout = None
        self._chips = []                      # [(index, x0, y0, x1, y1)] logical, content coordinates

    # ---------------------------------------------------------------- data
    def set_messages(self, messages, thinking):
        msgs = [(m.get("role"), m.get("text") or "", bool(m.get("error"))) for m in messages]
        if msgs != self.messages or thinking != self.thinking:
            self.messages, self.thinking = msgs, thinking
            self._layout = None
            if self.stick:
                self.scroll = 1e9             # clamped to the bottom when laid out
            self.invalidate()

    def set_empty(self, title, body):
        if (title, body) != self.empty:
            self.empty = (title, body)
            self.invalidate()

    # ---------------------------------------------------------------- layout (logical px)
    def bubble_w(self):
        return (self.w - 2 * self.PAD - 8) * 0.82

    def layout(self, th):
        """[(index, role, error, lines, x0, y0, x1, y1)] and the total content height."""
        key = (tuple(self.messages), self.thinking, th.scale)
        if self._layout and self._layout[0] == key:
            return self._layout[1], self._layout[2]
        items, y = [], self.PAD
        lh = self.SIZE * self.LINE
        inner = self.bubble_w() - 2 * self.BPX
        for i, (role, text, err) in enumerate(self.messages):
            lines = []
            for para in displayable(text).split("\n"):
                lines.extend(th.wrap(para, 600, self.SIZE, inner) if para.strip() else [""])
            while lines and not lines[-1]:
                lines.pop()
            lines = lines or [""]
            tw = max(th.text_width(s, 600, self.SIZE) for s in lines)
            chip = role == "assistant" and not err
            bw = max(tw, 62 if chip else 0) + 2 * self.BPX
            bh = len(lines) * lh + 2 * self.BPY + (24 if chip else 0)
            if role == "user":
                x1 = self.w - self.PAD - 8
                x0 = x1 - bw
            else:
                x0 = self.PAD
                x1 = x0 + bw
            items.append((i, role, err, lines, x0, y, x1, y + bh))
            y += bh + self.GAPY
        if self.thinking:
            items.append((-1, "dots", False, [], self.PAD, y, self.PAD + 64, y + lh + 2 * self.BPY))
            y += lh + 2 * self.BPY + self.GAPY
        total = y - self.GAPY + self.PAD if items else 0
        self._layout = (key, items, total)
        return items, total

    def max_scroll(self, th=None):
        th = th or (self.host.theme if self.host else T.Theme(1.0))
        return max(0.0, self.layout(th)[1] - self.h)

    def scroll_by(self, px):
        top = self.max_scroll()
        new = min(top, max(0.0, min(self.scroll, top) + px))
        self.stick = new >= top - 1
        if new != self.scroll:
            self.scroll = new
            self.invalidate()
            return True
        return False

    # ---------------------------------------------------------------- events
    def on_wheel(self, delta):
        self.scroll_by(-48 if delta > 0 else 48)
        return True

    def on_key(self, keysym):
        step = {"Prior": -self.h * 0.8, "Next": self.h * 0.8}.get(keysym)
        if step is None:
            return False
        self.scroll_by(step)
        return True

    def chip_at(self, lx, ly):
        cy = ly - self.y + min(self.scroll, self.max_scroll())
        cx = lx - self.x
        for i, x0, y0, x1, y1 in self._chips:
            if x0 <= cx <= x1 and y0 <= cy <= y1:
                return i
        return None

    def on_motion(self, lx, ly):
        pass

    def on_press(self, lx, ly, rx, ry):
        self._press_chip = self.chip_at(lx, ly)

    def on_release(self, lx, ly, inside):
        i = self.chip_at(lx, ly)
        if i is not None and i == getattr(self, "_press_chip", None) and 0 <= i < len(self.messages):
            if self.on_copy:
                self.on_copy(self.messages[i][1])
            self.copied = (i, (self.host.clock() if self.host else 0) + COPIED_S)
            self.invalidate()
            if self.host is not None and self.host.after is not None:
                self.host.after(int(COPIED_S * 1000) + 50, self.invalidate)

    # ---------------------------------------------------------------- drawing
    def animating(self, now):
        return self.thinking

    def content_key(self, now):
        dots = int(now * 3) % 3 if self.thinking else -1
        copied = self.copied[0] if self.copied and now < self.copied[1] else None
        return (tuple(self.messages), self.thinking, round(self.scroll, 1), self.empty, dots, copied)

    def sprite_key(self, now):
        return self.content_key(now)

    def draw(self, img, th, box, now):
        S = th.S
        x0, y0, x1, y1 = box
        items, total = self.layout(th)
        if not items:
            self._chips = []
            title, body = self.empty
            cx = (x0 + x1) / 2
            ic = th.icon("CatIcon", 34, T.ACCENT)
            top = y0 + S(self.h * 0.30)
            T.paste_icon(img, ic, cx - ic.width / 2, top - ic.height)
            T.text(img, (cx, top + S(24)), title, th.font(800, 14), T.TEXT, "ms")
            for k, line in enumerate(th.wrap(body, 600, 12.5, self.w - 70)):
                T.text(img, (cx, top + S(46 + 18 * k)), line, th.font(600, 12.5), T.MUTED, "ms")
            return
        off = min(self.scroll, max(0.0, total - self.h))
        self.scroll = off
        lh = self.SIZE * self.LINE
        f = th.font(600, self.SIZE)
        chips = []
        copied = self.copied[0] if self.copied and now < self.copied[1] else None
        for i, role, err, lines, bx0, by0, bx1, by1 in items:
            if by1 - off < 0 or by0 - off > self.h:
                if role == "assistant" and not err:
                    chips.append((i, bx0 + self.BPX - 2, by1 - self.BPY - 20, bx0 + self.BPX + 64, by1 - self.BPY + 2))
                continue
            b = (x0 + S(bx0), y0 + S(by0 - off), x0 + S(bx1), y0 + S(by1 - off))
            if role == "dots":
                T.rrect(img, b, S(14), fill=T.CARD)
                T.rrect(img, b, S(14), outline=T.LINE, width=max(1, S(1)))
                active = int(now * 3) % 3
                for k in range(3):
                    cx = b[0] + S(self.BPX + 9 + 14 * k)
                    cy = (b[1] + b[3]) / 2 - (S(2) if k == active else 0)
                    T.circle(img, cx, cy, S(3.2), T.MUTED if k == active else T.mix(T.LINE, T.MUTED, .45))
                continue
            if role == "user":
                fill, fg = T.ACCENT, T.WHITE
            elif err:
                fill, fg = T.ACCENT_SOFT, T.ACCENT_TEXT
            else:
                fill, fg = T.CARD, T.TEXT
            T.rrect(img, b, S(14), fill=fill)
            if role == "assistant" and not err:
                T.rrect(img, b, S(14), outline=T.LINE, width=max(1, S(1)))
            for k, line in enumerate(lines):
                if line:
                    T.text(img, (b[0] + S(self.BPX), b[1] + S(self.BPY + lh * k + lh / 2)), line, f, fg, "lm")
            if role == "assistant" and not err:
                cx0, cy1 = bx0 + self.BPX - 2, by1 - self.BPY + 2
                label = "Copied" if copied == i else "Copy"
                cw = th.text_width(label, 800, 11) + 30
                chip = (x0 + S(cx0), y0 + S(cy1 - 20 - off), x0 + S(cx0 + cw), y0 + S(cy1 - off))
                T.rrect(img, chip, S(10), fill=T.ACCENT_SOFT)
                ic = th.icon("copy", 12, T.ACCENT_TEXT)
                T.paste_icon(img, ic, chip[0] + S(8), (chip[1] + chip[3] - ic.height) // 2)
                T.text(img, (chip[0] + S(23), (chip[1] + chip[3]) / 2), label, th.font(800, 11), T.ACCENT_TEXT, "lm")
                chips.append((i, cx0, cy1 - 20, cx0 + cw, cy1))
        self._chips = chips
        if total > self.h:                                         # scrollbar
            track = (x1 - S(9), y0 + S(8), x1 - S(4), y1 - S(8))
            T.rrect(img, track, S(2.5), fill=T.SIDE)
            th_h = max(S(22), (track[3] - track[1]) * self.h / total)
            t = off / max(1.0, total - self.h)
            ty = track[1] + (track[3] - track[1] - th_h) * t
            T.rrect(img, (track[0], ty, track[2], ty + th_h), S(2.5), fill=T.mix(T.LINE, T.MUTED, .35))


class InputPill(W.Widget):
    """The white pill the text box sits in (accent outline while the box has focus)."""
    interactive = focusable = False
    margin = 0

    def __init__(self, x, y, w, h):
        super().__init__(x, y, w, h, bg=T.WIN)
        self.active = True

    def set_active(self, on):
        if on != self.active:
            self.active = on
            self.invalidate()

    def content_key(self, now):
        return (self.active,)

    def draw(self, img, th, box, now):
        T.rrect(img, box, (box[3] - box[1]) / 2, fill=T.CARD)
        T.rrect(img, box, (box[3] - box[1]) / 2, outline=T.ACCENT if self.active else T.LINE,
                width=max(1, round(1.5 * th.scale)))


class SendButton(W.Widget):
    focusable = False
    margin = 0

    def __init__(self, x, y, size, on_click):
        super().__init__(x, y, size, size, bg=T.WIN)
        self.on_click = on_click

    def draw(self, img, th, box, now):
        x0, y0, x1, y1 = box
        fill = T.ACCENT_HOVER if (self.hover or self.pressed) and not self.disabled else T.ACCENT
        if self.disabled:
            fill = T.mix(T.ACCENT, T.WIN, .55)
        T.circle(img, (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, fill)
        ic = th.icon("arrow-up", 17, T.WHITE)
        T.paste_icon(img, ic, (x0 + x1 - ic.width) // 2, (y0 + y1 - ic.height) // 2)

    def activate(self):
        if self.on_click:
            self.on_click()


# ------------------------------------------------------------------ the window
class ChatWindow:
    def __init__(self, root, ctl, *, anchor=None, on_close=None, scale=None):
        """anchor: callable -> (head_x, cat_top, cat_bottom) in screen px."""
        self.root, self.ctl, self.anchor, self.on_close = root, ctl, anchor, on_close
        self.alive, self.shown = True, False
        self._info = None
        hx, top, _ = anchor() if anchor else root.winfo_pointerxy() + (0,)
        work, dpi = win32.monitor_at(int(hx), int(top))
        self.work = work
        self.scale = scale or max(1.0, dpi / 96)
        self.theme = T.Theme(self.scale)
        S = self.theme.S
        self.top = tk.Toplevel(root)
        self.top.withdraw()
        self.top.title("Desk Cat chat")
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        self.canvas = tk.Canvas(self.top, width=S(WIN_W), height=S(WIN_H), bg=T.WIN, highlightthickness=0, bd=0)
        self.canvas.pack()
        self.host = W.Host(W.CanvasSurface(self.canvas), self.theme, after=self.top.after)
        self.host.on_escape = self.close
        self._build()
        self._bind()
        self.tail_top = self.tail_win = None
        unsub = ctl.subscribe(self._on_change)
        self._unsub = unsub if callable(unsub) else None
        self.refresh()

    # ---------------------------------------------------------------- build
    def _build(self):
        add = self.host.add
        S = self.theme.S
        self.header = add(ChatHeader(WIN_W, HEADER_H))
        self.new_btn = add(W.Button(WIN_W - 14 - 30 - 6 - 100, 11, "New chat", self.new_chat, w=100, h=30,
                                    bg=T.SIDE))
        add(W.CircleButton(WIN_W - 14 - 30, 11, "close", self.close, bg=T.SIDE))
        self.log = add(ChatLog(0, HEADER_H, WIN_W, LOG_H, on_copy=self.copy, clock=self.host.clock))
        self.connect_btn = add(W.Button((WIN_W - 170) / 2, HEADER_H + LOG_H * 0.30 + 82, "Connect an AI",
                                        lambda: self.ctl.open_settings("ai"), w=170, primary=True), visible=False)
        iy = HEADER_H + LOG_H + (INPUT_H - 40) / 2
        self.pill = add(InputPill(12, iy, WIN_W - 12 - 12 - 40 - 8, 40))
        self.send_btn = add(SendButton(WIN_W - 12 - 40, iy, 40, self.send))
        self.entry = tk.Entry(self.canvas, bd=0, relief="flat", highlightthickness=0, bg=T.CARD, fg=T.TEXT,
                              insertbackground=T.TEXT, font=("Segoe UI", -S(14)), disabledbackground=T.CARD)
        self._entry_item = self.canvas.create_window(S(12 + 16), S(iy + 20), anchor="w", window=self.entry,
                                                     width=S(WIN_W - 12 - 12 - 40 - 8 - 32), height=S(26))
        self._placeholder = False
        self._show_placeholder()

    def _bind(self):
        c, h, e = self.canvas, self.host, self.entry
        c.bind("<Motion>", lambda ev: h.pointer_move(ev.x, ev.y, ev.x_root, ev.y_root))
        c.bind("<ButtonPress-1>", lambda ev: h.pointer_down(ev.x, ev.y, ev.x_root, ev.y_root))
        c.bind("<ButtonRelease-1>", lambda ev: (h.pointer_up(ev.x, ev.y, ev.x_root, ev.y_root), self.focus_entry()))
        c.bind("<Leave>", lambda ev: h.pointer_leave())
        for wdg in (c, e):
            wdg.bind("<MouseWheel>", lambda ev: (self.log.on_wheel(ev.delta), "break")[1])
            wdg.bind("<Escape>", lambda ev: (self.close(), "break")[1])
        e.bind("<Return>", lambda ev: (self.send(), "break")[1])
        e.bind("<KP_Enter>", lambda ev: (self.send(), "break")[1])
        e.bind("<Prior>", lambda ev: (self.log.on_key("Prior"), "break")[1])
        e.bind("<Next>", lambda ev: (self.log.on_key("Next"), "break")[1])
        e.bind("<Key>", self._key_before, add=True)
        e.bind("<KeyRelease>", lambda ev: (self._show_placeholder(), self._sync_send()))
        e.bind("<FocusIn>", lambda ev: self.pill.set_active(True))
        e.bind("<FocusOut>", lambda ev: self.pill.set_active(False))
        e.bind("<<Paste>>", self._paste_before, add=True)
        self.top.protocol("WM_DELETE_WINDOW", self.close)

    # ---------------------------------------------------------------- text box with a placeholder
    def _show_placeholder(self):
        if not self._placeholder and not self.entry.get():
            self._placeholder = True
            self.entry.configure(fg=T.MUTED)
            self.entry.insert(0, PLACEHOLDER)
            self.entry.icursor(0)

    def _clear_placeholder(self):
        if self._placeholder:
            self._placeholder = False
            self.entry.delete(0, "end")
            self.entry.configure(fg=T.TEXT)

    def _key_before(self, ev):
        if self._placeholder:
            if ev.keysym in ("Left", "Right", "Home", "End", "BackSpace", "Delete"):
                self.entry.icursor(0)
                return "break"
            if ev.char and (ev.char.isprintable() or ev.keysym == "space"):
                self._clear_placeholder()
        return None

    def _paste_before(self, ev):
        self._clear_placeholder()

    def text(self):
        return "" if self._placeholder else self.entry.get()

    def focus_entry(self):
        if self.alive:
            self.entry.focus_set()
            if self._placeholder:
                self.entry.icursor(0)

    # ---------------------------------------------------------------- actions
    def send(self):
        text = self.text().strip()
        if not text:
            return
        if self.ctl.ai_send(text):
            self.entry.delete(0, "end")
            self._placeholder = False
            self._show_placeholder()
            self.log.stick = True
        self.refresh()

    def new_chat(self):
        self.ctl.ai_new_chat()
        self.log.stick = True
        self.focus_entry()

    def copy(self, text):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except tk.TclError:
            pass

    def _sync_send(self):
        info = self._info or {}
        self.send_btn.set_disabled(not info.get("connected") or info.get("state") == "thinking" or
                                   not self.text().strip())

    # ---------------------------------------------------------------- state -> widgets
    def _on_change(self, *_):
        if self.alive:
            self.refresh()

    def refresh(self):
        info = self._info = dict(self.ctl.ai_info() or {})
        name = info.get("connected_name")
        thinking = info.get("state") == "thinking"
        icon, status = "cat", None
        for p in info.get("providers") or ():
            if p.get("id") == info.get("connected"):
                icon = "terminal" if p.get("kind") == "cli" else "chip"
                status = p.get("status")
        if name:
            if thinking:
                line, color = "Thinking…", T.MUTED
            elif status == "signin":
                line, color = "Not signed in", T.ACCENT_TEXT
            elif status == "not_running":
                line, color = "Not running", T.ACCENT_TEXT
            else:
                line, color = "Connected", OK_GREEN
            self.header.set(name, line, color, icon)
            self.log.set_empty("Ask me anything", "I'll ask %s for you. Your chat isn't saved." % name)
        else:
            self.header.set("Desk Cat", "No AI connected", T.MUTED, "cat")
            self.log.set_empty("No AI connected yet", "Connect an AI app that's on this PC to chat.")
        msgs = info.get("messages") or []
        self.log.set_messages(msgs, thinking)
        self.host.set_visible([self.connect_btn], not name and not msgs)
        self.new_btn.set_disabled(not msgs and not thinking)
        self._sync_send()

    # ---------------------------------------------------------------- show / place / close
    def show(self):
        S = self.theme.S
        self.top.update_idletasks()
        if not self.shown:
            self.hwnd = win32.hwnd_of(self.top)
            win32.set_ex_style(self.hwnd, add=win32.WS_EX_TOOLWINDOW, remove=win32.WS_EX_APPWINDOW)
            self.reposition()
            self.top.deiconify()
            win32.round_corners(self.hwnd)
            self.shown = True
        else:
            self.reposition()
            self.top.deiconify()
        self.top.lift()
        self.top.focus_force()
        self.focus_entry()
        return S(WIN_W), S(WIN_H)

    def reposition(self):
        """Follow the cat (after a drag, a size change or a monitor change)."""
        if not self.alive or self.anchor is None:
            return
        S = self.theme.S
        hx, top, bottom = self.anchor()
        work, _ = win32.monitor_at(int(hx), int(top))
        x, y, below, tail_x = place((hx, top, bottom), (S(WIN_W), S(WIN_H)), work, S(TAIL_H))
        self.top.geometry(f"+{x}+{y}")
        self._place_tail(below, tail_x, y)

    def _place_tail(self, below, tail_x, y):
        try:
            if self.tail_win is None:
                from .critter import make_window
                self.tail_top, _, self.tail_win = make_window(self.root)
            img = tail_image(self.scale, below, T.SIDE if below else T.WIN, T.LINE)
            ty = y - img.height + 1 if below else y + self.theme.S(WIN_H) - 1
            self.tail_win.show(img, tail_x - img.width // 2, ty)
            win32.show_window(self.tail_win.hwnd, True)
        except Exception:                                  # the tail is decoration: never block the chat
            self.tail_win = None

    def raise_tail(self):
        if self.tail_win is not None:
            win32.reassert_topmost([self.tail_win.hwnd])

    def close(self):
        if not self.alive:
            return
        self.alive = False
        if self._unsub:
            self._unsub()
        if self.tail_win is not None:
            try:
                self.tail_win.close()
                self.tail_top.destroy()
            except (tk.TclError, OSError):
                pass
            self.tail_win = None
        try:
            self.top.destroy()
        except tk.TclError:
            pass
        if self.on_close:
            self.on_close()

    def snapshot(self):
        S = self.theme.S
        return self.host.snapshot((S(WIN_W), S(WIN_H)), T.WIN)
