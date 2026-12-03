"""DeskCat: wires the subsystems together and keeps the method facade the bench tools rely on
(DeskCat() zero-arg; state/render/poll/tick/draw_frame/... are methods looked up at call time)."""
import time
import tkinter as tk
from collections import OrderedDict

from . import behaviour, input_poll, render as rendering, scheduler, startup, ui_menu
from .config import SIZES, load_cfg, save_cfg
from .critter import Critter
from .geometry import RH, RW, X0, Y0
from .win32 import (GWL_EXSTYLE, HWND_TOPMOST, WS_EX_APPWINDOW, WS_EX_LAYERED, WS_EX_TOOLWINDOW,
                    WS_EX_TOPMOST, LayeredWindow, cursor_pos, last_input_tick, user32, work_area)


class DeskCat:
    def __init__(self):
        self.cfg = load_cfg()
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.geometry("10x10+0+0")
        self.root.update_idletasks()
        self.hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        ex = user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        ex = (ex | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST) & ~WS_EX_APPWINDOW
        user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, ex)
        self.win = LayeredWindow(self.hwnd)

        self.k = SIZES.get(self.cfg["size"], SIZES["Normal"])
        w, h = self.win_size()
        L, T, R, B = work_area()
        if self.cfg["x"] is None:
            self.x, self.y = R - w - 20, B - h
        else:
            self.x, self.y = self.cfg["x"], self.cfg["y"]
        self.clamp_to_screen()

        now = time.perf_counter()
        self.keys_down = set()
        self.taps = []                 # (time, paw, label)
        self.next_paw = 1
        self.last_input = now
        self.last_key = -9.0
        self.last_move = -9.0
        self.last_mouse = cursor_pos()
        self.buttons = {1: False, 2: False}
        self.click_t = -9.0
        self.pet_until = -9.0
        self.happy_until = -9.0
        self.hearts = []
        self.last_heart = -9.0
        self.sleep_start = None
        self.password = False
        self.last_pw_check = 0.0
        self.drag = None
        self.last_sig = None
        self.last_li = last_input_tick()
        self.cursor = self.last_mouse
        self.active = False                           # renderer awake (frame deadlines running)
        self.next_frame = 0.0
        self.static_frames = 0
        self.last_topmost = 0.0
        self.cache = OrderedDict()
        self.save_failed = False                      # last settings save failed (UI may show it)
        self.input = input_poll.PollInputSource()     # side-effect free; DeskCat.start() may swap in raw input
        self.input.labels_enabled = self.cfg["letters"]

        self.critter = Critter(self)
        self.build_menu()
        self.root.bind("<ButtonPress-1>", self.on_press)
        self.root.bind("<B1-Motion>", self.on_drag)
        self.root.bind("<ButtonRelease-1>", self.on_release)
        self.root.bind("<ButtonPress-3>", lambda e: self.menu.tk_popup(*cursor_pos()))
        self.tick()

    # ---------------------------------------------------------- geometry
    def win_size(self):
        return int(RW * self.k), int(RH * self.k)

    def clamp_to_screen(self):
        w, h = self.win_size()
        vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
        vw, vh = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
        self.x = max(vx - w // 2, min(self.x, vx + vw - w // 2))
        self.y = max(vy, min(self.y, vy + vh - h // 3))

    def to_reel(self, sx, sy):
        return X0 + (sx - self.x) / self.k, Y0 + (sy - self.y) / self.k
    # ---------------------------------------------------------- menu
    def build_menu(self):
        return ui_menu.build_menu(self)

    def apply(self):
        cx, by = self.x + self.win_size()[0] / 2, self.y + self.win_size()[1]
        self.cfg.update(coat=self.v_coat.get(), size=self.v_size.get(), desk=self.v_desk.get(),
                        letters=self.v_letters.get(), green=self.v_green.get())
        self.input.labels_enabled = self.cfg["letters"]
        self.k = SIZES[self.cfg["size"]]
        w, h = self.win_size()
        self.x, self.y = int(cx - w / 2), int(by - h)          # keep the desk anchored when resizing
        self.clamp_to_screen()
        self.save()

    def reset_pos(self):
        w, h = self.win_size()
        L, T, R, B = work_area()
        self.x, self.y = R - w - 20, B - h
        self.save()

    def toggle_startup(self):
        self.v_startup.set(startup.set_enabled(self.v_startup.get()))

    def save(self):
        """Persist settings + position. Never raises (config.save_cfg returns False on failure)."""
        self.cfg.update(x=int(self.x), y=int(self.y))
        ok = save_cfg(self.cfg)
        self.save_failed = not ok
        return ok

    def quit(self):
        try:
            self.save()
        finally:
            self.set_active(False)
            self.input.stop()
            self.root.destroy()

    # ---------------------------------------------------------- mouse on the cat
    def on_press(self, e):
        self.last_topmost = 0.0                     # clicking raised the cat over the mouse: restack next tick
        mx, my = cursor_pos()
        self.drag = (mx - self.x, my - self.y, mx, my, False)

    def on_drag(self, e):
        if not self.drag:
            return
        ox, oy, sx, sy, moved = self.drag
        mx, my = cursor_pos()
        if moved or abs(mx - sx) + abs(my - sy) > 4:
            self.x, self.y = mx - ox, my - oy
            self.drag = (ox, oy, sx, sy, True)
            user32.SetWindowPos(self.hwnd, HWND_TOPMOST, int(self.x), int(self.y), 0, 0, 0x0001 | 0x0010)

    def on_release(self, e):
        try:
            if self.drag and not self.drag[4]:                     # plain click = a little pet
                self.happy_until = time.perf_counter() + 1.2
                self.spawn_heart(time.perf_counter())
            elif self.drag:
                self.clamp_to_screen()
                self.save()
        finally:
            self.drag = None                                       # never leave a drag stuck (renderer awake)

    def spawn_heart(self, now):
        return behaviour.spawn_heart(self, now)

    # ---------------------------------------------------------- input (input_poll.py)
    def poll(self, now):
        """Bench seam (name kept): drain the input source and apply its events to the app state."""
        return input_poll.apply_events_legacy(self, self.input.drain(now, self.cursor), now)

    # ---------------------------------------------------------- state -> picture (behaviour.py, render.py)
    def state(self, now):
        return behaviour.state(self, now)

    def wag(self, now, idle):
        return behaviour.wag(self, now, idle)

    def signature(self, S):
        return rendering.signature(self, S)

    def cached(self, key, build, limit=96):
        return rendering.cached(self, key, build, limit)

    def build_body(self, img, c, coat_key, hx, hy):
        return rendering.build_body(self, img, c, coat_key, hx, hy)

    def build_keyboard(self, img, c, desk):
        return rendering.build_keyboard(self, img, c, desk)

    def render(self, S, now):
        return rendering.render(self, S, now)

    # ---------------------------------------------------------- loop (behaviour.py, scheduler.py)
    def animating(self, now):
        return behaviour.animating(self, now)

    def set_active(self, on):
        return scheduler.set_active(self, on)

    def draw_frame(self, now):
        return scheduler.draw_frame(self, now)

    def tick(self):
        return scheduler.tick(self)
