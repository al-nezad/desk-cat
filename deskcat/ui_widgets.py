"""Pillow-drawn widgets on a Tk canvas, plus the host that routes pointer, keyboard and focus.

Design (report 06 §4.1): every widget renders itself to one opaque Pillow sprite (anti-aliased shapes,
Nunito text) that is shown as one canvas image item. Only a widget whose look changed is re-rendered
(0.1-1 ms), so the settings window never stalls the cat's 60 fps loop. Sprites are opaque on the
widget's known background colour, so nothing depends on Tk alpha blending, and a Pillow composite of
the canvas items (``CanvasSurface.snapshot``) is exactly what the canvas shows.

Geometry is in logical px (100 % scale); ``Theme.S`` converts. The host converts pointer coordinates
back to logical px. All widget state logic is plain Python and unit-testable without Tk events
(``Host.pointer_*``, ``Host.key``); tests use ``MemorySurface``.
"""
import time

from PIL import ImageTk

from . import ui_theme as T

EASE_S = 0.15            # toggle knob animation (mockup: transition .15s)


def ease(t):
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


# ------------------------------------------------------------------ surfaces
class MemorySurface:
    """Test/offscreen surface: keeps sprites and positions in z-order, no Tk."""

    def __init__(self):
        self.items = {}                      # widget -> [img, x, y, visible]
        self.order = []

    def reserve(self, w):
        if w not in self.items:
            self.order.append(w)
            self.items[w] = [None, 0, 0, False]

    def place(self, w, img, x, y):
        self.reserve(w)
        self.items[w][:3] = [img, x, y]

    def show(self, w, on):
        if w in self.items:
            self.items[w][3] = on

    def snapshot(self, size, bg):
        out = T.canvas(size[0], size[1], bg)
        for w in self.order:
            img, x, y, vis = self.items[w]
            if vis and img is not None:
                out.alpha_composite(img.convert("RGBA"), (int(x), int(y))) if x >= 0 and y >= 0 else \
                    _paste_clipped(out, img, x, y)
        return out


def _paste_clipped(out, img, x, y):
    cx, cy = max(0, -int(x)), max(0, -int(y))
    if cx < img.width and cy < img.height:
        out.alpha_composite(img.convert("RGBA").crop((cx, cy, img.width, img.height)), (int(x) + cx, int(y) + cy))


class CanvasSurface:
    """Real surface: one canvas image item per widget. ``snapshot`` composites the canvas's own items."""

    def __init__(self, canvas):
        self.c = canvas
        self.items = {}                      # widget -> item id
        self.pil = {}                        # item id -> PIL image currently shown
        self.photos = {}                     # item id -> PhotoImage (keep a reference)

    def reserve(self, w):
        """Create the (empty, hidden) item now so stacking order = creation order, even if drawn later."""
        if w not in self.items:
            self.items[w] = self.c.create_image(0, 0, anchor="nw", state="hidden")

    def place(self, w, img, x, y):
        self.reserve(w)
        item = self.items[w]
        photo = ImageTk.PhotoImage(img, master=self.c)
        self.c.itemconfigure(item, image=photo)
        self.c.coords(item, int(x), int(y))
        self.photos[item], self.pil[item] = photo, img

    def show(self, w, on):
        item = self.items.get(w)
        if item is not None:
            self.c.itemconfigure(item, state="normal" if on else "hidden")

    def snapshot(self, size, bg):
        """Composite the canvas items in stacking order, using their live coords and images."""
        out = T.canvas(size[0], size[1], bg)
        for item in self.c.find_all():
            if self.c.itemcget(item, "state") == "hidden" or item not in self.pil:
                continue
            x, y = self.c.coords(item)
            _paste_clipped(out, self.pil[item], x, y)
        return out


# ------------------------------------------------------------------ host
class Host:
    def __init__(self, surface, theme, *, after=None, clock=time.perf_counter):
        self.surface, self.theme, self.after, self.clock = surface, theme, after, clock
        self.widgets = []
        self.hovered = self.captured = self.focused = None
        self.dirty = []
        self._flush_job = self._anim_job = None
        self.on_escape = None

    # -------------------------------------------------- registry and drawing
    def add(self, w, visible=True):
        """Register ``w`` on top of the stack. Hidden widgets are drawn only when first shown."""
        w.host = self
        self.widgets.append(w)
        self.surface.reserve(w)
        w.visible = visible
        if visible:
            self._render(w)
        return w

    def set_visible(self, widgets, on):
        for w in widgets:
            w.visible = on
            if on and (w._key is None or w._stale):
                self._render(w)
            self.surface.show(w, on)
            if not on and self.focused is w:
                self.set_focus(None)
            if not on and self.hovered is w:
                self.hovered = None
                w.on_leave()

    def invalidate(self, w):
        if w not in self.dirty:
            self.dirty.append(w)
        if self.after is None:
            self.flush()
        elif self._flush_job is None:
            self._flush_job = self.after(0, self.flush)
        if w.animating(self.clock()) and self._anim_job is None and self.after is not None:
            self._anim_job = self.after(16, self._anim_tick)

    def flush(self):
        self._flush_job = None
        dirty, self.dirty = self.dirty, []
        for w in dirty:
            if w.visible:
                self._render(w)
            else:
                w._stale = True                 # drawn when its page is shown

    def _render(self, w):
        key = (w.sprite_key(self.clock()), self.theme.scale)
        if key != w._key:
            w._sprite = w.render(self.theme, self.clock())
            w._key = key
        w._stale = False
        S, m = self.theme.S, w.margin
        self.surface.place(w, w._sprite, S(w.x - m), S(w.y - m + w.lift))
        self.surface.show(w, w.visible)

    def prewarm_step(self, budget_ms=4.0):
        """Draw a few hidden-page sprites ahead of time (call from idle ticks). True while work remains."""
        t0 = time.perf_counter()
        for w in self.widgets:
            if not w.visible and (w._key is None or w._stale):
                self._render(w)
                if (time.perf_counter() - t0) * 1000 > budget_ms:
                    return True
        return False

    def _anim_tick(self):
        self._anim_job = None
        now = self.clock()
        busy = False
        for w in self.widgets:
            if w.visible and w.animating(now - 0.05):     # one extra frame lands the final position
                self._render(w)
                busy = True
        if busy and self.after is not None:
            self._anim_job = self.after(16, self._anim_tick)

    def set_theme(self, theme):
        self.theme = theme
        for w in self.widgets:
            w._key = None
            if w.visible:
                self._render(w)
            else:
                w._stale = True

    def snapshot(self, size, bg=T.WIN):
        self.flush()
        return self.surface.snapshot(size, bg)

    # -------------------------------------------------- pointer (physical canvas px; rx/ry = screen px)
    def _logical(self, x, y):
        return x / self.theme.scale, y / self.theme.scale

    def widget_at(self, lx, ly):
        for w in reversed(self.widgets):
            if w.visible and w.interactive and not w.disabled and w.hit(lx, ly):
                return w
        return None

    def pointer_move(self, x, y, rx=0, ry=0):
        lx, ly = self._logical(x, y)
        if self.captured is not None:
            self.captured.on_drag(lx, ly, rx, ry)
            return
        w = self.widget_at(lx, ly)
        if w is not self.hovered:
            if self.hovered is not None:
                self.hovered.on_leave()
            self.hovered = w
            if w is not None:
                w.on_enter()
        if w is not None:
            w.on_motion(lx, ly)

    def wheel(self, x, y, delta):
        """Mouse wheel over a widget (delta > 0 = away from the user, like Tk's e.delta). True if used."""
        w = self.widget_at(*self._logical(x, y))
        return bool(w is not None and w.on_wheel(delta))

    def pointer_leave(self):
        if self.captured is None and self.hovered is not None:
            self.hovered.on_leave()
            self.hovered = None

    def pointer_down(self, x, y, rx=0, ry=0):
        self.pointer_move(x, y, rx, ry)
        w = self.hovered
        if w is not None:
            self.captured = w
            if w.focusable:
                self.set_focus(w, from_pointer=True)
            w.on_press(*self._logical(x, y), rx, ry)

    def pointer_up(self, x, y, rx=0, ry=0):
        w, self.captured = self.captured, None
        lx, ly = self._logical(x, y)
        if w is not None:
            w.on_release(lx, ly, w.visible and w.hit(lx, ly))
        self.pointer_move(x, y, rx, ry)

    # -------------------------------------------------- keyboard and focus
    def focus_order(self):
        return [w for w in self.widgets if w.visible and w.focusable and not w.disabled]

    def set_focus(self, w, from_pointer=False):
        old, self.focused = self.focused, w
        if old is not None and old is not w:
            old.set_focus(False)
        if w is not None:
            w.set_focus(True, show_ring=not from_pointer)

    def focus_step(self, step):
        order = self.focus_order()
        if not order:
            return
        i = order.index(self.focused) if self.focused in order else (-1 if step > 0 else 0)
        self.set_focus(order[(i + step) % len(order)])

    def key(self, keysym, shift=False):
        if keysym in ("Tab", "ISO_Left_Tab"):
            self.focus_step(-1 if (shift or keysym == "ISO_Left_Tab") else 1)
            return True
        if keysym == "Escape" and self.on_escape is not None:
            self.on_escape()
            return True
        if self.focused is not None and self.focused.visible:
            return bool(self.focused.on_key(keysym))
        return False


# ------------------------------------------------------------------ base widget
class Widget:
    interactive = True
    focusable = True
    margin = 3                 # logical px of sprite margin (room for the focus ring)
    radius = 12                # logical corner radius used by the focus ring
    ring_gap = 1

    def __init__(self, x, y, w, h, *, bg=T.WIN):
        self.x, self.y, self.w, self.h, self.bg = x, y, w, h, bg
        self.visible = True
        self.hover = self.pressed = self.focus = self.disabled = False
        self.ring = False          # focus ring only for keyboard focus (not after a click)
        self.lift = 0
        self.host = None
        self._key = self._sprite = None
        self._stale = False

    # state
    def hit(self, lx, ly):
        return self.x <= lx < self.x + self.w and self.y <= ly < self.y + self.h

    def sprite_key(self, now):
        return (self.hover, self.pressed, self.focus and self.ring, self.disabled) + tuple(self.content_key(now))

    def content_key(self, now):
        return ()

    def animating(self, now):
        return False

    def invalidate(self):
        if self.host is not None:
            self.host.invalidate(self)

    def set_disabled(self, on):
        if on != self.disabled:
            self.disabled = on
            if on:
                self.hover = self.pressed = False
            self.invalidate()

    def set_focus(self, on, show_ring=True):
        self.focus, self.ring = on, (on and show_ring)
        self.invalidate()

    # rendering
    def render(self, th, now):
        S, m = th.S, self.margin
        img = T.canvas(S(self.w + 2 * m), S(self.h + 2 * m), self.bg)
        box = (S(m), S(m), S(m) + S(self.w), S(m) + S(self.h))
        self.draw(img, th, box, now)
        if self.focus and self.ring and self.focusable:
            T.ring(img, box, S(self.radius), T.ACCENT, max(1, S(2)), gap=S(self.ring_gap) if self.ring_gap else 0)
        return img

    def draw(self, img, th, box, now):
        raise NotImplementedError

    # events
    def on_enter(self):
        self.hover = True
        self.invalidate()

    def on_leave(self):
        self.hover = False
        self.invalidate()

    def on_press(self, lx, ly, rx, ry):
        self.pressed = True
        self.invalidate()

    def on_motion(self, lx, ly):
        pass

    def on_wheel(self, delta):
        return False

    def on_drag(self, lx, ly, rx, ry):
        pass

    def on_release(self, lx, ly, inside):
        self.pressed = False
        self.invalidate()
        if inside and not self.disabled:
            self.activate()

    def activate(self):
        pass

    def on_key(self, keysym):
        if keysym in ("space", "Return", "KP_Enter"):
            self.activate()
            return True
        return False


# ------------------------------------------------------------------ static pieces
class Panel(Widget):
    """Static rounded panel (sidebar, card, title strip). ``extend`` grows the shape past the sprite so
    only some corners show as rounded (the sidebar has only its top-right corner rounded)."""
    interactive = focusable = False
    margin = 0

    def __init__(self, x, y, w, h, fill, *, bg=T.WIN, radius=14, extend=(0, 0, 0, 0), dividers=(), inset=14):
        super().__init__(x, y, w, h, bg=bg)
        self.fill, self.r, self.extend, self.dividers, self.inset = fill, radius, extend, tuple(dividers), inset

    def content_key(self, now):
        return (self.fill, self.dividers)

    def draw(self, img, th, box, now):
        S = th.S
        l, t, r, b = self.extend
        x0, y0, x1, y1 = box
        T.rrect(img, (x0 - S(l), y0 - S(t), x1 + S(r), y1 + S(b)), S(self.r), fill=self.fill)
        for dy in self.dividers:
            img.paste(T.rgb(T.LINE), (x0 + S(self.inset), y0 + S(dy), x1 - S(self.inset), y0 + S(dy) + max(1, S(1))))


class Label(Widget):
    """Static text. ``align`` 'l' / 'c' / 'r' within ``w``; ``wrap`` wraps to ``w``."""
    interactive = focusable = False
    margin = 0

    def __init__(self, x, y, text, *, size=14, weight=600, color=T.TEXT, bg=T.WIN, w=None, align="l",
                 wrap=False, line=1.45, theme=None, rows=1):
        self.size, self.weight, self.color, self.align, self.wrap_, self.line = size, weight, color, align, wrap, line
        self._measure = theme or T.Theme(1.0)
        self.text = text
        lines = self._lines(w)
        # +4 % +4 px: hinted glyphs at other scales run slightly wider than the 100 % measurement
        width = w if w is not None else max(self._measure.text_width(s, weight, size) for s in lines) * 1.04 + 4
        super().__init__(x, y, width, size * line * max(rows, len(lines)), bg=bg)

    def set_color(self, color):
        if color != self.color:
            self.color = color
            self.invalidate()

    def _lines(self, w):
        if self.wrap_ and w:
            return self._measure.wrap(self.text, self.weight, self.size, w) or [""]
        return [self.text]

    def set_text(self, text):
        if text != self.text:
            self.text = text
            self.invalidate()

    def content_key(self, now):
        return (self.text, self.color, self.bg)

    def draw(self, img, th, box, now):
        x0, y0, x1, y1 = box
        f = th.font(self.weight, self.size)
        lh = self.size * self.line
        for i, s in enumerate(th.wrap(self.text, self.weight, self.size, self.w) if self.wrap_ else [self.text]):
            yy = y0 + th.S(lh * i + lh / 2)
            if self.align == "c":
                T.text(img, ((x0 + x1) / 2, yy), s, f, self.color, "mm")
            elif self.align == "r":
                T.text(img, (x1 - 1, yy), s, f, self.color, "rm")
            else:
                T.text(img, (x0, yy), s, f, self.color, "lm")


class ValuePill(Widget):
    """Right-anchored accent pill with text (nap value). Mockup: .pill, 800 12.5 px, padding 1/10."""
    interactive = focusable = False
    margin = 0

    def __init__(self, right, y, text, *, bg=T.CARD):
        self.right, self.text = right, text
        w = self._width(text)
        super().__init__(right - w, y, w, 20, bg=bg)

    @staticmethod
    def _width(text):
        return round(T.Theme(1.0).text_width(text, 800, 12.5)) + 20

    def set_text(self, text):
        if text != self.text:
            self.text = text
            self.w = self._width(text)
            self.x = self.right - self.w
            self.invalidate()

    def content_key(self, now):
        return (self.text, self.w)

    def draw(self, img, th, box, now):
        x0, y0, x1, y1 = box
        T.rrect(img, box, (y1 - y0) / 2, fill=T.ACCENT_SOFT)
        T.text(img, ((x0 + x1) / 2, (y0 + y1) / 2), self.text, th.font(800, 12.5), T.ACCENT_TEXT, "mm")


class PreviewPane(Widget):
    """Dark rounded preview box (green when green screen is on) with the cat+mouse image bottom-centred."""
    interactive = focusable = False
    margin = 0

    def __init__(self, x, y, w=214, h=252, *, bg=T.WIN):
        super().__init__(x, y, w, h, bg=bg)
        self.image, self.image_w, self.green, self.version = None, 0, False, 0

    def set_image(self, image, logical_w, green):
        self.image, self.image_w, self.green = image, logical_w, green
        self.version += 1
        self.invalidate()

    def content_key(self, now):
        return (self.version,)

    def draw(self, img, th, box, now):
        S = th.S
        x0, y0, x1, y1 = box
        T.rrect(img, box, S(18), fill=T.GREEN if self.green else T.TILE_DARK)
        if self.image is not None:
            iw = S(self.image_w)
            ih = max(1, round(self.image.height * iw / max(1, self.image.width)))
            im = self.image.resize((max(1, iw), ih), T.Image.LANCZOS)
            im = T.contain(im, (x1 - x0) - S(12), (y1 - y0) - S(20)) if im.width > (x1 - x0) - S(12) or \
                im.height > (y1 - y0) - S(20) else im
            px = (x0 + x1 - im.width) // 2
            py = y1 - S(10) - im.height
            img.alpha_composite(im.convert("RGBA"), (int(px), int(py)))


# ------------------------------------------------------------------ interactive widgets
class NavItem(Widget):
    """Sidebar item: Hugeicon + label. Selected = soft peach pill, no left border (approved)."""
    margin = 2
    ring_gap = 0

    def __init__(self, x, y, icon, label, *, selected=False, on_select=None, w=154, h=41, bg=T.SIDE):
        super().__init__(x, y, w, h, bg=bg)
        self.icon, self.label, self.selected, self.on_select = icon, label, selected, on_select
        self.badge = False                 # orange "!" dot (e.g. an update is available)

    def content_key(self, now):
        return (self.selected, self.badge)

    def set_badge(self, on):
        if on != self.badge:
            self.badge = on
            self.invalidate()

    def set_selected(self, on):
        if on != self.selected:
            self.selected = on
            self.invalidate()

    def colors(self):
        if self.selected:
            return T.ACCENT_SOFT, T.ACCENT_TEXT
        if self.hover:
            return T.NAV_HOVER, T.TEXT
        return None, T.MUTED

    def draw(self, img, th, box, now):
        S = th.S
        x0, y0, x1, y1 = box
        fill, fg = self.colors()
        if fill:
            T.rrect(img, box, S(12), fill=fill)
        icon = th.icon(self.icon, 21, fg)
        T.paste_icon(img, icon, x0 + S(12), (y0 + y1 - icon.height) // 2)
        T.text(img, (x0 + S(43), (y0 + y1) / 2), self.label, th.font(700, 14), fg, "lm")
        if self.badge:
            draw_badge(img, th, x1 - S(22), (y0 + y1) / 2)

    def activate(self):
        if self.on_select:
            self.on_select(self)


def draw_badge(img, th, cx, cy, d=17):
    """Orange circle with a white '!' (update available)."""
    S = th.S
    T.circle(img, cx, cy, S(d) / 2, T.ACCENT)
    T.text(img, (cx, cy + S(0.5)), "!", th.font(800, 12), T.WHITE, "mm")


class CircleButton(Widget):
    """Title-bar button (minimise / close): 30 px circle, glyph drawn as strokes (no font glyph)."""
    focusable = False
    margin = 0

    def __init__(self, x, y, glyph, on_click, *, size=30, bg=T.WIN):
        super().__init__(x, y, size, size, bg=bg)
        self.glyph, self.on_click = glyph, on_click

    def draw(self, img, th, box, now):
        S = th.S
        x0, y0, x1, y1 = box
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        hot = self.hover or self.pressed
        if hot:
            T.circle(img, cx, cy, (x1 - x0) / 2, T.ACCENT_SOFT if not self.pressed else T.mix(T.ACCENT_SOFT, T.ACCENT, .25))
        col, lw = (T.ACCENT_TEXT if hot else T.MUTED), max(1.0, 1.5 * th.scale)
        if self.glyph == "close":
            d = S(4.5)
            T.stroke(img, [(cx - d, cy - d), (cx + d, cy + d)], col, lw)
            T.stroke(img, [(cx - d, cy + d), (cx + d, cy - d)], col, lw)
        else:
            d = S(5)
            T.stroke(img, [(cx - d, cy), (cx + d, cy)], col, lw)

    def activate(self):
        if self.on_click:
            self.on_click()


class TitleBar(Widget):
    """Custom 44 px title bar: icon + 'Desk Cat'. Dragging it moves the window with plain geometry calls
    (no native WM_ENTERSIZEMOVE modal loop, which would starve the cat's frame clock)."""
    focusable = False
    margin = 0

    def __init__(self, x, y, w, h, title, *, icon=None, get_pos=None, set_pos=None, bg=T.WIN):
        super().__init__(x, y, w, h, bg=bg)
        self.title, self.icon_img, self.get_pos, self.set_pos = title, icon, get_pos, set_pos
        self.drag0 = None

    def content_key(self, now):
        return (id(self.icon_img),)

    def sprite_key(self, now):           # hover/press do not change the look
        return self.content_key(now)

    def draw(self, img, th, box, now):
        S = th.S
        x0, y0, x1, y1 = box
        if self.icon_img is not None:
            ic = T.contain(self.icon_img.convert("RGBA"), S(22), S(22))
            img.alpha_composite(ic, (x0 + S(16) + (S(22) - ic.width) // 2, y0 + S(11) + (S(22) - ic.height) // 2))
        else:
            T.paste_icon(img, th.icon("CatIcon", 22, T.ACCENT), x0 + S(16), y0 + S(11))
        T.text(img, (x0 + S(47), (y0 + y1) / 2), self.title, th.font(800, 14), T.TEXT, "lm")

    def on_enter(self):
        self.hover = True

    def on_leave(self):
        self.hover = False

    def on_press(self, lx, ly, rx, ry):
        self.drag0 = (rx, ry) + tuple(self.get_pos()) if self.get_pos else None

    def on_drag(self, lx, ly, rx, ry):
        if self.drag0 and self.set_pos:
            sx, sy, wx, wy = self.drag0
            self.set_pos(wx + rx - sx, wy + ry - sy)

    def on_release(self, lx, ly, inside):
        self.drag0 = None


class Button(Widget):
    """Pill button, 214x38. Primary = accent (Done); secondary = white; soft = peach-grey (on white cards)."""
    radius = 19

    def __init__(self, x, y, text, on_click=None, *, w=214, h=38, primary=False, soft=False, bg=T.WIN):
        super().__init__(x, y, w, h, bg=bg)
        self.text, self.on_click, self.primary, self.soft = text, on_click, primary, soft
        self.radius = h / 2

    def set_text(self, text):
        if text != self.text:
            self.text = text
            self.invalidate()

    def content_key(self, now):
        return (self.text, self.primary)

    def colors(self):
        if self.primary:
            fill = T.ACCENT_HOVER if (self.hover or self.pressed) else T.ACCENT
            if self.pressed:
                fill = T.mix(T.ACCENT_HOVER, "#000000", .08)
            fg = T.WHITE
        elif self.soft:
            fill = T.mix(T.SIDE, T.LINE, .5) if self.hover else T.SIDE
            if self.pressed:
                fill = T.LINE
            fg = T.TEXT
        else:
            fill = T.SIDE if self.hover else T.CARD
            if self.pressed:
                fill = T.mix(T.SIDE, T.LINE, .6)
            fg = T.TEXT
        if self.disabled:
            fill, fg = T.mix(fill, self.bg, .55), T.mix(fg, self.bg, .55)
        return fill, fg

    def draw(self, img, th, box, now):
        x0, y0, x1, y1 = box
        fill, fg = self.colors()
        T.rrect(img, box, (y1 - y0) / 2, fill=fill)
        T.text(img, ((x0 + x1) / 2, (y0 + y1) / 2), self.text, th.font(700, 14), fg, "mm")

    def activate(self):
        if self.on_click:
            self.on_click()


class Segmented(Widget):
    """Pill segmented control (size). Track h 40, pad 4; segment = text width + 30, gap 4."""
    radius = 20

    def __init__(self, x, y, options, value, on_change=None, *, bg=T.WIN):
        self.options = list(options)
        th = T.Theme(1.0)
        self.seg_w = [round(th.text_width(o, 700, 14)) + 30 for o in self.options]
        w = sum(self.seg_w) + 4 * (len(self.options) + 1)
        super().__init__(x, y, w, 40, bg=bg)
        self.value, self.on_change, self.hover_i = value, on_change, None

    def seg_rects(self):
        """Logical (x0, y0, x1, y1) per segment."""
        out, cx = [], self.x + 4
        for sw in self.seg_w:
            out.append((cx, self.y + 4, cx + sw, self.y + 36))
            cx += sw + 4
        return out

    def index_at(self, lx, ly):
        for i, (x0, y0, x1, y1) in enumerate(self.seg_rects()):
            if x0 - 2 <= lx < x1 + 2 and self.y <= ly < self.y + self.h:
                return i
        return None

    def content_key(self, now):
        return (self.value, self.hover_i)

    def set_value(self, v, notify=False):
        if v in self.options and v != self.value:
            self.value = v
            self.invalidate()
            if notify and self.on_change:
                self.on_change(v)

    def draw(self, img, th, box, now):
        S = th.S
        x0, y0, x1, y1 = box
        T.rrect(img, box, (y1 - y0) / 2, fill=T.SIDE)
        for i, (o, (sx0, sy0, sx1, sy1)) in enumerate(zip(self.options, self.seg_rects())):
            rx0, ry0 = x0 + S(sx0 - self.x), y0 + S(sy0 - self.y)
            rx1, ry1 = x0 + S(sx1 - self.x), y0 + S(sy1 - self.y)
            on = o == self.value
            if on:
                T.shadow(img, (rx0, ry0, rx1, ry1), (ry1 - ry0) / 2, "#5a3d2a", 0.13, S(4), dy=S(1))
                T.rrect(img, (rx0, ry0, rx1, ry1), (ry1 - ry0) / 2, fill=T.CARD)
            fg = T.ACCENT_TEXT if on else (T.TEXT if self.hover_i == i else T.MUTED)
            T.text(img, ((rx0 + rx1) / 2, (ry0 + ry1) / 2), o, th.font(700, 14), fg, "mm")

    def on_leave(self):
        self.hover_i = None
        super().on_leave()

    def on_motion(self, lx, ly):
        i = self.index_at(lx, ly)
        if i != self.hover_i:
            self.hover_i = i
            self.invalidate()

    def on_press(self, lx, ly, rx, ry):
        self._press_i = self.index_at(lx, ly)
        super().on_press(lx, ly, rx, ry)

    def on_release(self, lx, ly, inside):
        self.pressed = False
        i = self.index_at(lx, ly) if inside else None
        if i is not None and i == getattr(self, "_press_i", None):
            self.set_value(self.options[i], notify=True)
        self.invalidate()

    def on_key(self, keysym):
        i = self.options.index(self.value) if self.value in self.options else 0
        if keysym in ("Left", "Up"):
            self.set_value(self.options[max(0, i - 1)], notify=True)
            return True
        if keysym in ("Right", "Down"):
            self.set_value(self.options[min(len(self.options) - 1, i + 1)], notify=True)
            return True
        return False


class Toggle(Widget):
    """42x24 pill switch, knob 18 px, 150 ms eased slide (mockup .tog)."""

    radius = 12

    def __init__(self, x, y, value=False, on_change=None, *, bg=T.CARD):
        super().__init__(x, y, 42, 24, bg=bg)
        self.value, self.on_change = bool(value), on_change
        self.anim_from, self.anim_t0 = float(self.value), -1e9

    def clock(self):
        return self.host.clock() if self.host is not None else time.perf_counter()

    def knob(self, now):
        """0.0 (off, left) .. 1.0 (on, right)."""
        target = float(self.value)
        p = ease((now - self.anim_t0) / EASE_S)
        return self.anim_from + (target - self.anim_from) * p

    def animating(self, now):
        return now - self.anim_t0 < EASE_S

    def content_key(self, now):
        return (round(self.knob(now) * 12),)

    def set_value(self, v, notify=False, animate=True):
        v = bool(v)
        if v == self.value:
            return
        now = self.clock()
        self.anim_from = self.knob(now) if animate else float(v)
        self.anim_t0 = now if animate else -1e9
        self.value = v
        self.invalidate()
        if notify and self.on_change:
            self.on_change(v)

    def activate(self):
        self.set_value(not self.value, notify=True)

    def draw(self, img, th, box, now):
        S = th.S
        x0, y0, x1, y1 = box
        k = round(self.knob(now) * 12) / 12
        fill = T.mix(T.TOGGLE_OFF, T.ACCENT, k)
        if self.disabled:
            fill = T.mix(fill, self.bg, .5)
        T.rrect(img, box, (y1 - y0) / 2, fill=fill)
        kx = x0 + S(3 + 18 * k)
        ky = y0 + S(3)
        T.shadow(img, (kx, ky, kx + S(18), ky + S(18)), S(9), "#000000", 0.2, S(3), dy=S(1))
        T.circle(img, kx + S(9), ky + S(9), S(9), T.WHITE)


class Slider(Widget):
    """Range slider: 4 px track, accent fill, 16 px white thumb with accent ring. Live ``on_change``;
    ``on_commit`` on release / key. Arrow keys ±step, PageUp/Down ±4 steps, Home/End."""
    radius = 8

    def __init__(self, x, y, w, lo, hi, step, value, on_change=None, on_commit=None, *, bg=T.CARD):
        super().__init__(x, y, w, 20, bg=bg)
        self.lo, self.hi, self.step = lo, hi, step
        self.value = self.snap(value)
        self.on_change, self.on_commit = on_change, on_commit
        self.dragging = False

    def snap(self, v):
        v = min(self.hi, max(self.lo, v))
        return int(self.lo + round((v - self.lo) / self.step) * self.step)

    def frac(self):
        return (self.value - self.lo) / (self.hi - self.lo)

    def value_at(self, lx):
        t = (lx - (self.x + 8)) / max(1, self.w - 16)
        return self.snap(self.lo + t * (self.hi - self.lo))

    def content_key(self, now):
        return (self.value, self.dragging)

    def set_value(self, v, notify=False):
        v = self.snap(v)
        if v != self.value:
            self.value = v
            self.invalidate()
            if notify and self.on_change:
                self.on_change(v)

    def draw(self, img, th, box, now):
        S = th.S
        x0, y0, x1, y1 = box
        cy = (y0 + y1) / 2
        tx0, tx1 = x0 + S(8), x1 - S(8)
        T.rrect(img, (tx0, cy - S(2), tx1, cy + S(2)), S(2), fill=T.TOGGLE_OFF)
        tx = tx0 + (tx1 - tx0) * self.frac()
        T.rrect(img, (tx0, cy - S(2), max(tx0 + 1, tx), cy + S(2)), S(2), fill=T.ACCENT)
        r = S(8) + (S(1) if (self.hover or self.dragging) else 0)
        T.shadow(img, (tx - r, cy - r, tx + r, cy + r), r, "#000000", 0.18, S(3), dy=S(1))
        T.circle(img, tx, cy, r, T.ACCENT)
        T.circle(img, tx, cy, r - max(1, S(2)), T.WHITE)

    def on_press(self, lx, ly, rx, ry):
        self.dragging = True
        self.pressed = True
        self.set_value(self.value_at(lx), notify=True)
        self.invalidate()

    def on_drag(self, lx, ly, rx, ry):
        self.set_value(self.value_at(lx), notify=True)

    def on_release(self, lx, ly, inside):
        self.dragging = self.pressed = False
        self.invalidate()
        if self.on_commit:
            self.on_commit(self.value)

    def on_key(self, keysym):
        d = {"Left": -1, "Down": -1, "Right": 1, "Up": 1, "Prior": 4, "Next": -4}.get(keysym)
        if keysym == "Home":
            self.set_value(self.lo, notify=True)
        elif keysym == "End":
            self.set_value(self.hi, notify=True)
        elif d is not None:
            self.set_value(self.value + d * self.step, notify=True)
        else:
            return False
        if self.on_commit:
            self.on_commit(self.value)
        return True


class RadioGroup:
    """Arrow-key navigation over a grid of selectable widgets (coat tiles, desk swatches)."""

    def __init__(self, members, cols):
        self.members, self.cols = members, cols
        for m in members:
            m.group = self

    def move(self, member, keysym):
        d = {"Left": -1, "Right": 1, "Up": -self.cols, "Down": self.cols}.get(keysym)
        if d is None:
            return False
        i = self.members.index(member) + d
        if 0 <= i < len(self.members):
            target = self.members[i]
            if target.host is not None:
                target.host.set_focus(target)
            target.activate()
        return True


class Selectable(Widget):
    group = None

    def __init__(self, x, y, w, h, key, *, selected=False, on_select=None, bg=T.WIN):
        super().__init__(x, y, w, h, bg=bg)
        self.key, self.selected, self.on_select = key, selected, on_select

    def set_selected(self, on):
        if on != self.selected:
            self.selected = on
            self.invalidate()

    def activate(self):
        if self.on_select:
            self.on_select(self.key)

    def on_key(self, keysym):
        if self.group is not None and self.group.move(self, keysym):
            return True
        return super().on_key(keysym)


class CoatTile(Selectable):
    """71x107 tile: dark preview area (real cat image), white two-line label; selected = 2 px accent
    border + peach label. Hover lifts the tile 2 px."""
    radius = 14

    def __init__(self, x, y, key, label, *, w=71, h=107, **kw):
        super().__init__(x, y, w, h, key, **kw)
        self.label, self.image, self.version = label, None, 0

    def set_image(self, image):
        self.image = image
        self.version += 1
        self.invalidate()

    def on_enter(self):
        self.lift = -2
        super().on_enter()

    def on_leave(self):
        self.lift = 0
        super().on_leave()

    def content_key(self, now):
        return (self.selected, self.version)

    def draw(self, img, th, box, now):
        S = th.S
        x0, y0, x1, y1 = box
        r = S(14)
        border = T.ACCENT if self.selected else T.TILE_DARK
        T.rrect(img, box, r, fill=border)
        b = max(1, S(2))
        inner = (x0 + b, y0 + b, x1 - b, y1 - b)
        T.rrect(img, inner, r - b, fill=T.TILE_DARK)
        label_h = S(36)
        lab = (inner[0], inner[3] - label_h, inner[2], inner[3])
        # label strip: square top, rounded bottom (tile has overflow:hidden)
        T.rrect(img, (lab[0], lab[1] - S(16), lab[2], lab[3]), r - b, fill=T.ACCENT_SOFT if self.selected else T.CARD)
        img.paste(T.rgb(T.TILE_DARK), (inner[0], lab[1] - S(16), inner[2], lab[1]))
        if self.image is not None:
            im = T.contain(self.image.convert("RGBA"), S(62), S(64))
            px = (inner[0] + inner[2] - im.width) // 2
            py = inner[1] + S(4) + (S(64) - im.height)
            img.alpha_composite(im, (int(px), int(py)))
        fg = T.ACCENT_TEXT if self.selected else T.TEXT
        f = th.font(700, 11.5)
        lines = th.wrap(self.label, 700, 11.5, self.w - 6)
        lh = S(11.5 * 1.2)
        top = (lab[1] + lab[3]) / 2 - lh * len(lines) / 2
        for i, s in enumerate(lines):
            T.text(img, ((lab[0] + lab[2]) / 2, top + lh * i + lh / 2), s, f, fg, "mm")


class Swatch(Selectable):
    """56x32 desk-colour chip: case colour, key bar, accent bar; selected = accent border + peach ring."""
    radius = 11
    margin = 6
    ring_gap = 4

    def __init__(self, x, y, key, colors, *, w=56, h=32, **kw):
        super().__init__(x, y, w, h, key, **kw)
        self.colors = colors

    def content_key(self, now):
        return (self.selected,)

    def draw(self, img, th, box, now):
        S = th.S
        x0, y0, x1, y1 = box
        case, key, acc = self.colors
        if self.selected:
            T.rrect(img, (x0 - S(3), y0 - S(3), x1 + S(3), y1 + S(3)), S(14), fill=T.ACCENT_SOFT)
            T.rrect(img, box, S(11), fill=T.ACCENT)
            b = max(1, S(2))
            T.rrect(img, (x0 + b, y0 + b, x1 - b, y1 - b), S(9), fill=case)
        else:
            T.rrect(img, box, S(11), fill=T.mix(case, "#000000", .1))
            T.rrect(img, (x0 + max(1, S(1)), y0 + max(1, S(1)), x1 - max(1, S(1)), y1 - max(1, S(1))), S(10), fill=case)
        T.rrect(img, (x0 + S(7), y0 + S(7), x1 - S(7), y0 + S(13)), S(3), fill=key)
        T.rrect(img, (x0 + S(7), y0 + S(16), x0 + S(17), y0 + S(22)), S(3), fill=acc)


class ProgressBar(Widget):
    """Thin rounded progress bar (accent fill on a soft track); value 0..1."""
    interactive = focusable = False
    margin = 0

    def __init__(self, x, y, w, h=8, *, bg=T.WIN):
        super().__init__(x, y, w, h, bg=bg)
        self.value = 0.0

    def set_value(self, v):
        v = min(1.0, max(0.0, float(v or 0)))
        if round(v * 400) != round(self.value * 400):
            self.value = v
            self.invalidate()

    def content_key(self, now):
        return (round(self.value * 400),)

    def draw(self, img, th, box, now):
        x0, y0, x1, y1 = box
        r = (y1 - y0) / 2
        T.rrect(img, box, r, fill=T.TOGGLE_OFF)
        if self.value > 0:
            T.rrect(img, (x0, y0, max(x0 + 2 * r, x0 + (x1 - x0) * self.value), y1), r, fill=T.ACCENT)


class ProviderRow(Widget):
    """One AI app on Settings → AI: icon, name, status line, and a green 'Connected' pill when it is the one in
    use. The action button next to it is a separate Button."""
    interactive = focusable = False
    margin = 0
    GREEN, GREEN_SOFT = "#1e7a3f", "#dff3e5"

    def __init__(self, x, y, w, h, name, icon, *, bg=T.CARD):
        super().__init__(x, y, w, h, bg=bg)
        self.name, self.icon, self.detail, self.connected = name, icon, "", False

    def set(self, detail, connected):
        if (detail, connected) != (self.detail, self.connected):
            self.detail, self.connected = detail, connected
            self.invalidate()

    def content_key(self, now):
        return (self.detail, self.connected)

    def draw(self, img, th, box, now):
        S = th.S
        x0, y0, x1, y1 = box
        cy = (y0 + y1) / 2
        ic = th.icon(self.icon, 20, T.ACCENT_TEXT if self.connected else T.TEXT)
        T.paste_icon(img, ic, x0, cy - ic.height / 2)
        T.text(img, (x0 + S(32), cy - S(2)), self.name, th.font(800, 13.5), T.TEXT, "ls")
        T.text(img, (x0 + S(32), cy + S(14)), self.detail, th.font(600, 11.5), T.MUTED, "ls")
        if self.connected:
            label = "Connected"
            w = th.text_width(label, 700, 11.5) + 18
            pill = (x1 - S(w), cy - S(11), x1, cy + S(11))
            T.rrect(img, pill, S(11), fill=self.GREEN_SOFT)
            T.text(img, ((pill[0] + pill[2]) / 2, cy), label, th.font(700, 11.5), self.GREEN, "mm")


def unwrap(text):
    """Markdown-style paragraphs: a line that continues the one above (not blank, not a '#' heading, not a
    '- '/'* '/'• ' bullet) is joined to it, so hard-wrapped release notes re-wrap to the box width."""
    out = []
    for raw in (text or "").replace("\r\n", "\n").split("\n"):
        s = raw.strip()
        starts = not s or s.startswith("#") or s[:2] in ("- ", "* ", "• ")
        if out and out[-1].strip() and not starts and not out[-1].strip().startswith("#"):
            out[-1] = out[-1].rstrip() + " " + s
        else:
            out.append(raw)
    return out


class NotesBox(Widget):
    """Scrollable, read-only release notes on a white card. Plain text; '- '/'* ' lines become bullets with a
    hanging indent, '#' lines are bold, ** and backticks are dropped. Wheel / arrows / PageUp/Down scroll."""
    radius = 14
    PAD, SIZE, LINE = 14, 12.5, 1.5

    def __init__(self, x, y, w, h, text="", *, bg=T.WIN):
        super().__init__(x, y, w, h, bg=bg)
        self.text, self.scroll = text, 0
        self._lines_cache = None

    def set_text(self, text):
        if text != self.text:
            self.text, self.scroll, self._lines_cache = text, 0, None
            self.invalidate()

    def content_key(self, now):
        return (self.text, self.scroll)

    def lines(self, th):
        """[(text, weight, indent_px_logical)] wrapped to the box width at the theme's scale."""
        key = (self.text, th.scale)
        if self._lines_cache and self._lines_cache[0] == key:
            return self._lines_cache[1]
        out, width = [], self.w - 2 * self.PAD - 10
        for raw in unwrap(self.text):
            s = raw.strip().replace("**", "").replace("`", "").replace("→", ">")    # Nunito has no arrow
            if not s:
                out.append(("", 600, 0))
                continue
            weight, bullet = 600, False
            if s.startswith("#"):
                s, weight = s.lstrip("#").strip(), 800
            elif s[:2] in ("- ", "* ", "• "):
                s, bullet = s[2:].strip(), True
            ind = 14 if bullet else 0
            for i, part in enumerate(th.wrap(s, weight, self.SIZE, width - ind) or [""]):
                out.append((("• " if bullet and i == 0 else "") + part, weight, 0 if (bullet and i == 0) else ind))
        while out and not out[-1][0]:
            out.pop()
        self._lines_cache = (key, out)
        return out

    def visible_rows(self):
        return max(1, int((self.h - 2 * self.PAD) // (self.SIZE * self.LINE)))

    def max_scroll(self, th=None):
        return max(0, len(self.lines(th or (self.host.theme if self.host else T.Theme(1.0)))) - self.visible_rows())

    def scroll_by(self, rows):
        new = min(self.max_scroll(), max(0, self.scroll + rows))
        if new != self.scroll:
            self.scroll = new
            self.invalidate()
            return True
        return False

    def on_wheel(self, delta):
        self.scroll_by(-3 if delta > 0 else 3)
        return True

    def on_key(self, keysym):
        step = {"Up": -1, "Down": 1, "Prior": -self.visible_rows(), "Next": self.visible_rows()}.get(keysym)
        if keysym == "Home":
            step = -self.scroll
        elif keysym == "End":
            step = self.max_scroll()
        if step is None:
            return False
        self.scroll_by(step)
        return True

    def draw(self, img, th, box, now):
        S = th.S
        x0, y0, x1, y1 = box
        T.rrect(img, box, S(14), fill=T.CARD)
        lines = self.lines(th)
        lh = self.SIZE * self.LINE
        rows = self.visible_rows()
        top = y0 + S(self.PAD)
        for i, (s, weight, ind) in enumerate(lines[self.scroll:self.scroll + rows]):
            if s:
                T.text(img, (x0 + S(self.PAD + ind), top + S(lh * i + lh / 2)), s, th.font(weight, self.SIZE),
                       T.TEXT, "lm")
        if len(lines) > rows:                                   # scrollbar
            track = (x1 - S(10), y0 + S(10), x1 - S(6), y1 - S(10))
            T.rrect(img, track, S(2), fill=T.SIDE)
            th_h = max(S(18), (track[3] - track[1]) * rows / len(lines))
            t = self.scroll / max(1, len(lines) - rows)
            ty = track[1] + (track[3] - track[1] - th_h) * t
            T.rrect(img, (track[0], ty, track[2], ty + th_h), S(2), fill=T.mix(T.LINE, T.MUTED, .35))
