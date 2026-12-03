"""The animal mouse: its click-through layered window and chase physics."""
import math
import time
import tkinter as tk

from PIL import Image

from .geometry import CRIT, CRIT_SCALE, SS, X0, Y0
from .mouse_art import draw_mouse_running, draw_mouse_sitting
from .render import CritCtx
from .timing import MOUSE_BLINK, MOUSE_EAR, MOUSE_SNIFF, in_window
from .win32 import (GWL_EXSTYLE, WS_EX_APPWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
                    WS_EX_TOPMOST, WS_EX_TRANSPARENT, LayeredWindow, user32)


class Critter:
    """A real little mouse in its own click-through window. Sits by the keyboard facing you,
    chases your cursor while you use the mouse, runs home when you stop."""

    def __init__(self, app):
        self.app = app
        self.top = tk.Toplevel(app.root)
        self.top.overrideredirect(True)
        self.top.geometry("4x4+0+0")
        self.top.update_idletasks()
        self.hwnd = user32.GetParent(self.top.winfo_id()) or self.top.winfo_id()
        ex = user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        ex = (ex | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE) \
            & ~WS_EX_APPWINDOW
        user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, ex)
        self.win = LayeredWindow(self.hwnd)
        self.px, self.py = self.home()
        self.vx = self.vy = self.speed = 0.0
        self.face, self.ph, self.mode = 1, 0.0, "sit"
        self.last_t = time.perf_counter()
        self.img, self.sig, self.shown = None, None, None

    def kc(self):
        return self.app.k * CRIT_SCALE

    def side(self):
        return max(8, int(CRIT * self.kc()))

    def home(self):                                   # just left of the keyboard
        a = self.app
        return a.x + (205 - X0) * a.k, a.y + (1440 - Y0) * a.k

    def center(self):
        return self.px, self.py - self.side() * 0.45

    def update(self, now):
        a = self.app
        dt = min(0.05, max(0.001, now - self.last_t))
        self.last_t = now
        s = self.side()
        chasing = now - a.last_move < 1.4 and not a.drag
        if chasing:
            mx, my = a.cursor
            tx, ty = mx + s * 0.45, my + s * 1.05     # trot along just below-right of the pointer
        else:
            tx, ty = self.home()
        dx, dy = tx - self.px, ty - self.py
        dist = math.hypot(dx, dy)
        if not chasing and dist < 3 and self.speed < 40:
            self.px, self.py, self.vx, self.vy = tx, ty, 0.0, 0.0   # settled at home (follows the cat)
        else:
            want = min(1700.0, dist * 7.0) / dist if dist > 0.5 else 0.0
            f = 1 - math.exp(-dt * 10)
            self.vx += (dx * want - self.vx) * f
            self.vy += (dy * want - self.vy) * f
            self.px += self.vx * dt
            self.py += self.vy * dt
        self.speed = math.hypot(self.vx, self.vy)
        if self.speed > 60:
            self.mode = "run"
        elif self.speed < 25:
            self.mode = "sit"
        if abs(self.vx) > 30:
            self.face = 1 if self.vx > 0 else -1
        self.ph += self.speed * dt / max(4.0, s * 0.11)

    @staticmethod
    def sit_animating(now):
        return in_window(now, MOUSE_BLINK) or in_window(now, MOUSE_SNIFF) or in_window(now, MOUSE_EAR)

    def draw(self, now):
        s, kc = self.side(), self.kc()
        age = now - self.app.click_t
        hop = math.sin(math.pi * age / 0.35) * s * 0.2 if 0 <= age < 0.35 else 0.0
        if self.mode == "sit":
            blink = in_window(now, MOUSE_BLINK)
            sniff = round(1.5 * math.sin(now * 11)) if in_window(now, MOUSE_SNIFF) else 0
            ear = 2 if in_window(now, MOUSE_EAR) else 0
            sig = ("sit", blink, sniff, ear, kc)
        else:
            sig = ("run", round(self.ph * 6), self.face, kc)
        if sig != self.sig:
            img = Image.new("RGBA", (s * SS, s * SS), (0, 0, 0, 0))
            c = CritCtx(img, kc)
            if self.mode == "sit":
                draw_mouse_sitting(c, blink, sniff, ear)
            else:
                draw_mouse_running(c, self.ph)
                if self.face < 0:
                    img = img.transpose(Image.FLIP_LEFT_RIGHT)
            self.img, self.sig = img.reduce(SS), sig
            self.shown = None
        pos = (int(self.px - s / 2), int(self.py - s * 172 / 180 - hop))
        if pos == self.shown:
            return False
        self.win.show(self.img, *pos)
        self.shown = pos
        return True
