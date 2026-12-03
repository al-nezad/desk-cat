"""
Desk Cat: a tiny always-on-top cat that types when you type, plus a pet mouse that chases your cursor.

- Any key press: the cat taps a paw and a keycap pops up (letters/digits only).
- Mouse move: the little (animal) mouse runs after the cursor; the cat's eyes follow it.
  Stop moving and the mouse runs home beside the keyboard and sits facing you.
- Mouse click: the little mouse hops.
- Hover + wiggle the cursor over its head: it gets petted (happy eyes, hearts).
- No input for a while: it naps. Any input wakes it.
- Typing into a native Windows password box: eyes closed, no letters shown.

Drag the cat to move it. Right-click it for coats, size, desk colours, green screen,
start-with-Windows and quit. Settings: %APPDATA%\\DeskCat\\settings.json

Input is read by polling key/mouse state (GetAsyncKeyState); nothing is logged or saved.
Needs: Windows, Python 3, pip install pillow
Run:   pythonw desk_cat.pyw
"""
import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import subprocess
import sys
import time
import tkinter as tk
from collections import OrderedDict

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import catart as A  # noqa: E402

# give dark coats a soft grey rim so they stay visible on dark desktops
for _c in A.COATS.values():
    if not _c["light"] and _c["outline"] == _c["base"]:
        _c["outline"] = (78, 78, 78)

# ------------------------------------------------------------------ win32
user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32
winmm = ctypes.windll.winmm                     # timeBeginPeriod(1) only while animating (see DeskCat.set_active)
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    user32.SetProcessDPIAware()

VP = ctypes.c_void_p
user32.GetDC.restype = VP
user32.GetDC.argtypes = [VP]
user32.GetParent.restype = VP
user32.GetParent.argtypes = [VP]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [VP, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [VP, ctypes.c_int, ctypes.c_ssize_t]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetClassNameW.argtypes = [VP, ctypes.c_wchar_p, ctypes.c_int]
user32.SetWindowPos.argtypes = [VP, VP, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
gdi32.CreateCompatibleDC.restype = VP
gdi32.CreateCompatibleDC.argtypes = [VP]
gdi32.CreateDIBSection.restype = VP
gdi32.CreateDIBSection.argtypes = [VP, VP, ctypes.c_uint, ctypes.POINTER(VP), VP, wt.DWORD]
gdi32.SelectObject.restype = VP
gdi32.SelectObject.argtypes = [VP, VP]
gdi32.DeleteObject.argtypes = [VP]
kernel32.CreateMutexW.restype = VP


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hwndActive", VP), ("hwndFocus", VP),
                ("hwndCapture", VP), ("hwndMenuOwner", VP), ("hwndMoveSize", VP), ("hwndCaret", VP),
                ("rcCaret", wt.RECT)]


user32.UpdateLayeredWindow.argtypes = [VP, VP, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE), VP,
                                       ctypes.POINTER(wt.POINT), wt.DWORD, ctypes.POINTER(BLENDFUNCTION),
                                       wt.DWORD]
user32.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.POINTER(GUITHREADINFO)]

GWL_EXSTYLE, GWL_STYLE = -20, -16
WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_APPWINDOW = 0x80000, 0x80, 0x8, 0x40000
ES_PASSWORD = 0x20
HWND_TOPMOST = VP(-1)


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


_lii = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))


def last_input_tick():
    """System-wide time of the last key/mouse event: one cheap call instead of scanning every key."""
    user32.GetLastInputInfo(ctypes.byref(_lii))
    return _lii.dwTime


class LayeredWindow:
    """Pushes a PIL RGBA image to a per-pixel-alpha window via UpdateLayeredWindow."""

    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.screen = user32.GetDC(None)
        self.mem = gdi32.CreateCompatibleDC(self.screen)
        self.bmp = None
        self.bits = VP()
        self.size = None
        self.blend = BLENDFUNCTION(0, 0, 255, 1)        # AC_SRC_OVER, AC_SRC_ALPHA

    def _alloc(self, w, h):
        bi = BITMAPINFOHEADER()
        bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.biWidth, bi.biHeight = w, -h                 # top-down
        bi.biPlanes, bi.biBitCount = 1, 32
        bmp = gdi32.CreateDIBSection(self.mem, ctypes.byref(bi), 0, ctypes.byref(self.bits), None, 0)
        gdi32.SelectObject(self.mem, bmp)
        if self.bmp:
            gdi32.DeleteObject(self.bmp)
        self.bmp, self.size = bmp, (w, h)

    def show(self, img, x, y):
        w, h = img.size
        if self.size != (w, h):
            self._alloc(w, h)
        data = img.convert("RGBa").tobytes("raw", "BGRa")   # premultiplied BGRA
        ctypes.memmove(self.bits, data, w * h * 4)
        user32.UpdateLayeredWindow(self.hwnd, self.screen, ctypes.byref(wt.POINT(int(x), int(y))),
                                   ctypes.byref(wt.SIZE(w, h)), self.mem, ctypes.byref(wt.POINT(0, 0)),
                                   0, ctypes.byref(self.blend), 2)


def cursor_pos():
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def work_area():
    r = wt.RECT()
    user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)
    return r.left, r.top, r.right, r.bottom


def password_focused():
    gi = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    if not user32.GetGUIThreadInfo(0, ctypes.byref(gi)) or not gi.hwndFocus:
        return False
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(gi.hwndFocus, buf, 64)
    if "edit" not in buf.value.lower():
        return False
    return bool(user32.GetWindowLongPtrW(gi.hwndFocus, GWL_STYLE) & ES_PASSWORD)


# ------------------------------------------------------------------ settings
CFG_DIR = os.path.join(os.environ.get("APPDATA", HERE), "DeskCat")
CFG = os.path.join(CFG_DIR, "settings.json")
STARTUP_LNK = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup\Desk Cat.lnk")
DEFAULTS = dict(coat="pepper", size="Normal", desk="classic", letters=True, green=False, x=None, y=None,
                nap_after=45)
SIZES = {"Big": 0.35, "Normal": 0.24, "Small": 0.18, "Mini": 0.13}
COAT_NAMES = {"pepper": "Black · green eyes", "gold": "Black · gold eyes", "calico": "Calico",
              "greywhite": "Grey & white", "silver": "Silver shaded", "mochi": "Mochi", "luna": "Luna",
              "tortie": "Tortie"}


def load_cfg():
    try:
        with open(CFG, encoding="utf-8") as f:
            return {**DEFAULTS, **json.load(f)}
    except Exception:
        return dict(DEFAULTS)


def save_cfg(cfg):
    os.makedirs(CFG_DIR, exist_ok=True)
    with open(CFG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


# ------------------------------------------------------------------ animation timing
FRAME = 1 / 60                 # render deadline spacing: stable 60 fps while anything animates
IDLE_POLL_MS = 16              # input polling while nothing animates (renderer asleep)
CAT_BLINK = (4.3, 0.12)        # (period, duration) in seconds
TAIL_BURST = (7.0, 2.2)        # idle tail sway: a lazy burst every 7 s
MOUSE_BLINK, MOUSE_SNIFF, MOUSE_EAR = (3.7, 0.13), (2.6, 0.7), (5.3, 0.25)


def in_window(now, window):
    period, duration = window
    return now % period < duration


# ------------------------------------------------------------------ cat view
X0, Y0, RW, RH = 150, 640, 810, 840          # crop of the reel's coordinate space shown in the window
SS = 3                                       # supersample (3x keeps the small cat crisp)
HEAD = (570, 870)


class WinCtx(A.Ctx):
    def __init__(self, img, k):
        self.img = img
        self.d = ImageDraw.Draw(img)
        self.s = 1.0
        self.k = k

    def T(self, x, y):
        return ((x - X0) * self.k * SS, (y - Y0) * self.k * SS)

    def R(self, r):
        return r * self.k * SS

    def line(self, pts, fill, width, d=None, caps=True):
        # PIL's joint="curve" costs a pie-slice per vertex; round joints with plain dots instead
        d = d or self.d
        P = [self.T(*p) for p in pts]
        w = max(1, int(self.R(width)))
        d.line(P, fill=fill, width=w)
        r = w / 2
        dots = P if caps else P[1:-1]
        if w > 2:
            for x, y in dots:
                d.ellipse([x - r, y - r, x + r, y + r], fill=fill)


KEY_LABEL = {**{v: chr(v) for v in range(0x30, 0x3A)}, **{v: chr(v) for v in range(0x41, 0x5B)},
             **{v: str(v - 0x60) for v in range(0x60, 0x6A)}}
POLL_VKS = [v for v in range(0x08, 0xFF) if v not in (0x10, 0x11, 0x12, 0x15, 0x19)]


# ------------------------------------------------------------------ the little mouse (the animal)
CRIT = 180                     # critter canvas in its own units; feet rest at y=172
CRIT_SCALE = 1.25              # relative to the cat's size
WS_EX_TRANSPARENT, WS_EX_NOACTIVATE = 0x20, 0x08000000
GREY, GREY_D, BELLY = (152, 150, 160), (100, 98, 110), (228, 224, 228)
PINK, PINK_D, BEAD, WHITE = (244, 168, 178), (214, 120, 136), (20, 20, 24), (255, 255, 255)


class CritCtx(WinCtx):
    def T(self, x, y):
        return (x * self.k * SS, y * self.k * SS)


def draw_mouse_sitting(c, blink, sniff, ear):
    """Sitting up, facing you."""
    c.line(A.bezier((112, 160), (152, 170), (172, 138), (150, 110), 14), PINK_D, 5)        # tail
    for ex in (56, 124):                                                                    # ears
        c.ell(ex, 50 - ear, 24, 24, GREY_D)
        c.ell(ex, 50 - ear, 22, 22, GREY)
        c.ell(ex, 52 - ear, 14, 14, PINK)
    c.ell(90, 128, 40, 44, GREY_D)                                                          # body
    c.ell(90, 128, 38, 42, GREY)
    c.ell(90, 140, 25, 28, BELLY)
    c.ell(72, 169, 11, 5, PINK)                                                             # feet
    c.ell(108, 169, 11, 5, PINK)
    c.ell(90, 82, 36, 32, GREY_D)                                                           # head
    c.ell(90, 82, 34, 30, GREY)
    c.ell(90, 97, 16, 11, BELLY)                                                            # muzzle
    c.ell(80, 121, 6.5, 5.5, PINK)                                                          # little hands
    c.ell(100, 121, 6.5, 5.5, PINK)
    for x in (76, 104):                                                                     # bead eyes
        if blink:
            c.line([(x - 6, 81), (x + 6, 81)], BEAD, 3, caps=False)
        else:
            c.ell(x, 80, 6.5, 7.5, BEAD)
            c.ell(x - 2, 77, 2.3, 2.3, WHITE)
    c.ell(90, 91 + sniff, 5.5, 4.2, PINK_D)                                                 # nose
    c.line([(90, 95 + sniff), (90, 100)], GREY_D, 1.6, caps=False)
    for sgn in (-1, 1):                                                                     # whiskers
        for dy, ang in ((-3, -7), (1, 0), (5, 7)):
            c.line([(90 + sgn * 12, 95 + dy + sniff), (90 + sgn * 44, 95 + dy + ang)], (118, 116, 126), 1.4,
                   caps=False)


def draw_mouse_running(c, ph):
    """Side view, running right (mirrored for left)."""
    bob = -3 * abs(math.sin(ph))
    tail = [(42 - i * 4, 140 + bob + 7 * math.sin(ph * 0.8 + i * 0.55) * (i / 9)) for i in range(10)]
    c.line(tail, PINK_D, 4.5)
    for lx, off in ((64, 0.0), (114, math.pi)):                                             # far legs
        a = ph + off + math.pi / 2
        c.ell(lx + 8 * math.sin(a), 166 - max(0.0, math.cos(a)) * 6, 9, 4.5, PINK_D)
    c.ell(84, 135 + bob, 47, 30, GREY_D)                                                    # body
    c.ell(84, 135 + bob, 45, 28, GREY)
    c.ell(90, 149 + bob, 32, 11, BELLY)
    for lx, off in ((72, math.pi), (122, 0.0)):                                             # near legs
        a = ph + off
        c.ell(lx + 9 * math.sin(a), 167 - max(0.0, math.cos(a)) * 7, 10, 5, PINK)
    c.ell(130, 120 + bob, 27, 23, GREY_D)                                                   # head
    c.ell(130, 120 + bob, 25, 21, GREY)
    c.ell(152, 125 + bob, 19, 12, GREY)                                                     # snout
    c.ell(170, 123 + bob, 4.5, 4, PINK_D)                                                   # nose
    c.ell(117, 95 + bob, 18, 18, GREY_D)                                                    # ear
    c.ell(117, 95 + bob, 16, 16, GREY)
    c.ell(119, 96 + bob, 10, 10, PINK)
    c.ell(143, 114 + bob, 4.5, 5.2, BEAD)                                                   # eye
    c.ell(142, 112 + bob, 1.7, 1.7, WHITE)
    for dy, ang in ((-3, -6), (1, 0), (5, 6)):
        c.line([(160, 126 + dy + bob), (178, 126 + dy + ang + bob)], (118, 116, 126), 1.3, caps=False)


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
        m = tk.Menu(self.root, tearoff=0)
        self.v_coat = tk.StringVar(value=self.cfg["coat"])
        self.v_size = tk.StringVar(value=self.cfg["size"])
        self.v_desk = tk.StringVar(value=self.cfg["desk"])
        self.v_letters = tk.BooleanVar(value=self.cfg["letters"])
        self.v_green = tk.BooleanVar(value=self.cfg["green"])
        self.v_startup = tk.BooleanVar(value=os.path.exists(STARTUP_LNK))
        coats = tk.Menu(m, tearoff=0)
        for key, label in COAT_NAMES.items():
            coats.add_radiobutton(label=label, variable=self.v_coat, value=key, command=self.apply)
        sizes = tk.Menu(m, tearoff=0)
        for s in SIZES:
            sizes.add_radiobutton(label=s, variable=self.v_size, value=s, command=self.apply)
        desks = tk.Menu(m, tearoff=0)
        for d in A.DESKS:
            desks.add_radiobutton(label=d.capitalize(), variable=self.v_desk, value=d, command=self.apply)
        m.add_cascade(label="Coat", menu=coats)
        m.add_cascade(label="Size", menu=sizes)
        m.add_cascade(label="Desk colours", menu=desks)
        m.add_separator()
        m.add_checkbutton(label="Show key letters", variable=self.v_letters, command=self.apply)
        m.add_checkbutton(label="Green screen", variable=self.v_green, command=self.apply)
        m.add_checkbutton(label="Start with Windows", variable=self.v_startup, command=self.toggle_startup)
        m.add_separator()
        m.add_command(label="Move to bottom-right", command=self.reset_pos)
        m.add_command(label="Quit", command=self.quit)
        self.menu = m

    def apply(self):
        cx, by = self.x + self.win_size()[0] / 2, self.y + self.win_size()[1]
        self.cfg.update(coat=self.v_coat.get(), size=self.v_size.get(), desk=self.v_desk.get(),
                        letters=self.v_letters.get(), green=self.v_green.get())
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
        if self.v_startup.get():
            pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
            if not os.path.exists(pyw):
                pyw = sys.executable
            ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);"
                  "$s.TargetPath=$env:TGT;$s.Arguments='\"'+$env:ARG+'\"';$s.WorkingDirectory=$env:WD;$s.Save()")
            env = {**os.environ, "LNK": STARTUP_LNK, "TGT": pyw, "ARG": os.path.abspath(__file__), "WD": HERE}
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env,
                           creationflags=0x08000000)
        elif os.path.exists(STARTUP_LNK):
            os.remove(STARTUP_LNK)
        self.v_startup.set(os.path.exists(STARTUP_LNK))

    def save(self):
        self.cfg.update(x=int(self.x), y=int(self.y))
        save_cfg(self.cfg)

    def quit(self):
        self.save()
        self.set_active(False)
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
        if self.drag and not self.drag[4]:                     # plain click = a little pet
            self.happy_until = time.perf_counter() + 1.2
            self.spawn_heart(time.perf_counter())
        elif self.drag:
            self.clamp_to_screen()
            self.save()
        self.drag = None

    def spawn_heart(self, now):
        if now - self.last_heart > 0.45:
            self.hearts.append((now, 480 + 220 * (len(self.hearts) % 2)))
            self.last_heart = now

    # ---------------------------------------------------------- input polling
    def poll(self, now):
        li = last_input_tick()
        if li != self.last_li or self.keys_down:                # something happened (or keys still held)
            self.last_li = li
            down = set(vk for vk in POLL_VKS if user32.GetAsyncKeyState(vk) & 0x8000)
            new = down - self.keys_down
            released = self.keys_down - down
            for vk in new:
                self.taps.append((now, self.next_paw, KEY_LABEL.get(vk)))
                self.next_paw ^= 1
                self.last_key = self.last_input = now
            if (not new and not released and not down and self.cursor == self.last_mouse
                    and not any(user32.GetAsyncKeyState(v) & 0x8000 for v in (1, 2, 4))):
                # a key went down and up between two polls: still tap, just without a letter
                self.taps.append((now, self.next_paw, None))
                self.next_paw ^= 1
                self.last_key = self.last_input = now
            self.keys_down = down
        self.taps = [t for t in self.taps if now - t[0] < 0.8][-6:]

        mx, my = self.cursor
        px, py = self.last_mouse
        if abs(mx - px) + abs(my - py) > 1:
            self.last_move = self.last_input = now
            over_head = math.hypot(*(a - b for a, b in zip(self.to_reel(mx, my), HEAD))) < 175
            if over_head and not self.drag:
                self.pet_until = now + 0.5
                self.spawn_heart(now)
        self.last_mouse = (mx, my)
        for b, vk in ((1, 0x01), (2, 0x02)):
            state = bool(user32.GetAsyncKeyState(vk) & 0x8000)
            if state and not self.buttons[b]:
                self.click_t = self.last_input = now
            self.buttons[b] = state

        if now - self.last_pw_check > 0.3:
            self.password = password_focused()
            self.last_pw_check = now

    # ---------------------------------------------------------- state -> picture
    def state(self, now):
        idle = now - self.last_input
        sleeping = idle > self.cfg["nap_after"]
        if sleeping and self.sleep_start is None:
            self.sleep_start = now
        if not sleeping:
            self.sleep_start = None
        petting = now < self.pet_until or now < self.happy_until

        m = self.critter
        if m.speed > 25 or now - self.last_move < 1.4 or now - self.last_key > 1.0:
            look = self.to_reel(*m.center())                    # watch the mouse
        else:
            look = (600, 1360)                                  # typing: eyes on the keys

        lp = rp = 0.0
        pops = []
        for t0, paw, label in self.taps:
            age = now - t0
            if age < 0.2:
                lift = math.sin(math.pi * age / 0.2)
                if paw == 0:
                    lp = max(lp, lift)
                else:
                    rp = max(rp, lift)
            if label and self.cfg["letters"] and not self.password and age < 0.75:
                pops.append((age, label, paw))
        pops = pops[-4:]

        eyes = "open"
        head = (max(-12, min(12, (look[0] - 570) * 0.03)), max(-6, min(8, (look[1] - 900) * 0.015)))
        zs = []
        if sleeping:
            eyes = "closed"
            ts = now - self.sleep_start
            head = (0, 18 + 5 * math.sin(ts * 2.6))
            zs = [((((ts + i * 0.45) % 1.35) / 1.3), i) for i in range(3) if ((ts + i * 0.45) % 1.35) < 1.3]
            look = None
        elif petting:
            eyes = "happy"
            wig = math.sin(now * 7)
            head = (6 * wig, 6 + 4 * abs(wig))
        elif self.password:
            eyes = "slit"
        elif in_window(now, CAT_BLINK):
            eyes = "blink"

        self.hearts = [h for h in self.hearts if now - h[0] < 1.0]
        hearts = [((now - t0) / 1.0, hx) for t0, hx in self.hearts]
        click = (now - self.click_t) / 0.35 if now - self.click_t < 0.35 else None
        return dict(coat=self.cfg["coat"], desk=self.cfg["desk"], head=head, look=look, eyes=eyes, lp=lp, rp=rp, pops=pops, zs=zs, hearts=hearts, click=click, wag=self.wag(now, idle))

    def wag(self, now, idle):
        # tail sways while you're active, then only in short lazy bursts (lets idle frames be skipped)
        if idle < 6:
            amp = 1.0
        else:
            period, duration = TAIL_BURST
            ph = now % period
            amp = math.sin(math.pi * ph / duration) if ph < duration else 0.0
        return round(14 * amp * math.sin(now * 2.4), 1)

    def signature(self, S):
        r = lambda v: round(v, 2) if isinstance(v, float) else v
        look = None if S["look"] is None else (round(S["look"][0] / 4), round(S["look"][1] / 4))
        return (S["coat"], S["desk"], S["eyes"], look, tuple(map(r, S["head"])), r(S["lp"]), r(S["rp"]), len(S["pops"]), len(S["zs"]), len(S["hearts"]),
                S["click"] is not None, S["wag"], self.k, self.cfg["green"], self.x, self.y)

    # ---------------------------------------------------------- cached layers (keep frames cheap)
    def cached(self, key, build, limit=96):
        hit = self.cache.get(key)
        if hit is not None:
            self.cache.move_to_end(key)
            return hit
        w, h = self.win_size()
        img = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
        build(img, WinCtx(img, self.k))
        box = img.getbbox() or (0, 0, 1, 1)
        hit = (img.crop(box), box[:2])
        self.cache[key] = hit
        while len(self.cache) > limit:
            self.cache.popitem(last=False)
        return hit

    def build_body(self, img, c, coat_key, hx, hy):
        C = A.COATS[coat_key]
        if C["outline"] != C["base"]:
            A.silhouette(c, c.d, C["outline"], 3.5, hx, hy)
        mask = Image.new("L", img.size, 0)
        A.silhouette(c, ImageDraw.Draw(mask), 255, 0, hx, hy)
        layer = Image.new("RGB", img.size, C["base"])
        ld = ImageDraw.Draw(layer)
        for part, px, py, rx, ry, col in C["patches"]:
            ox, oy = (hx, hy) if part == "h" else (0, 0)
            c.ell(px + ox, py + oy, rx, ry, col, 0, ld)
        img.paste(layer, (0, 0), mask)
        if C["ear"]:
            c.poly([(470 + hx, 846 + hy), (474 + hx, 778 + hy), (528 + hx, 806 + hy)], C["ear"], 4)
            c.poly([(612 + hx, 806 + hy), (666 + hx, 778 + hy), (670 + hx, 846 + hy)], C["ear"], 4)
        det = C["detail"]
        c.line(A.bezier((500, 1075), (482, 1150), (498, 1230), (512, 1282)), det, 4)
        c.line(A.bezier((640, 1075), (658, 1150), (642, 1230), (628, 1282)), det, 4)

    def build_keyboard(self, img, c, desk):
        D = A.DESKS[desk]
        c.rrect(276, 1308, 934, 1458, 20, D["case"])
        c.rrect(276, 1440, 934, 1458, 8, tuple(int(v * 0.75) for v in D["case"]))

        # The keyboard faces the cat, so from the viewer's side the key layout is rotated 180°:
        # the space bar sits at the top edge, under the cat's paws (as in the promo reel).
        def key(x0, y0, x1, y1, r, col):
            c.rrect(294 + 916 - x1, 1320 + 1438 - y1, 294 + 916 - x0, 1320 + 1438 - y0, r, col)

        for r, (y, n) in enumerate([(1320, 15), (1347, 15), (1374, 14), (1401, 14)]):
            kw = (916 - 294 - (n - 1) * 5) / n
            for k in range(n):
                kx = 294 + k * (kw + 5)
                col = D["key"]
                if k in (0, n - 1) or (r == 3 and k in (1, n - 2)):
                    col = D["mod"]
                if (r, k) in ((0, 0), (2, 0), (3, n - 1)):
                    col = D["acc"]
                key(kx, y, kx + kw, y + 22, 5, col)
        key(294, 1428, 380, 1438, 4, D["mod"])
        key(386, 1428, 820, 1438, 4, D["key"])
        key(826, 1428, 916, 1438, 4, D["mod"])

    def render(self, S, now):
        w, h = self.win_size()
        img = Image.new("RGBA", (w * SS, h * SS), (40, 40, 40, 0))
        c = WinCtx(img, self.k)
        if self.cfg["green"]:
            img.paste((33, 180, 85, 255), (0, 0, img.size[0], img.size[1]))
        C = A.COATS[S["coat"]]
        hx, hy = round(S["head"][0]), round(S["head"][1])
        # tail (sways every frame, cheap)
        wag = S["wag"]
        tail = A.bezier((680, 1210), (800, 1230), (780, 1075 + wag * 0.3), (868, 1062 + wag), 16)
        if C["outline"] != C["base"]:
            c.line(tail, C["outline"], 38)
        c.line(tail, C["tail"], 32)
        # body + head silhouette with patches (cached per head offset)
        layer, pos = self.cached(("body", S["coat"], self.k, hx, hy),
                                 lambda im, cc: self.build_body(im, cc, S["coat"], hx, hy))
        img.alpha_composite(layer, pos)
        # face
        for (ex, ey), col in zip((A.EYE_L, A.EYE_R), C["eyes"]):
            A.draw_eye(c, ex + hx, ey + hy, col, S["eyes"], S["look"], C["light"])
        if C["nose"]:
            c.poly([(564 + hx, 950 + hy), (580 + hx, 950 + hy), (572 + hx, 960 + hy)], C["nose"], 2)
        wcol = (120, 120, 120) if C["light"] else (190, 190, 190)
        for sgn, x0 in ((-1, 492), (1, 652)):
            for dy, ang in ((-6, -10), (4, 0), (14, 10)):
                c.line([(x0 + hx, 960 + dy + hy), (x0 + sgn * 46 + hx, 960 + dy + ang + hy)], wcol, 2, caps=False)
        # keyboard (cached)
        layer, pos = self.cached(("kb", S["desk"], self.k), lambda im, cc: self.build_keyboard(im, cc, S["desk"]))
        img.alpha_composite(layer, pos)
        A.draw_paws(c, S)
        if S["pops"] or S["zs"] or S["hearts"]:
            fx = Image.new("RGBA", img.size, (0, 0, 0, 0))
            fc = WinCtx(fx, self.k)
            A.draw_keypops(fc, S)
            A.draw_extras(fc, S)
            img.alpha_composite(fx)
        return img.reduce(SS)

    # ---------------------------------------------------------- loop
    def animating(self, now):
        """True while anything on screen can change: the renderer then runs on 60 fps deadlines."""
        idle = now - self.last_input
        mouse = self.critter
        return bool(
            self.drag or self.taps or self.hearts
            or mouse.speed > 1 or now - self.last_move < 1.5          # chase + eyes following
            or now - self.click_t < 0.4                               # mouse hop
            or now < self.pet_until or now < self.happy_until
            or idle > self.cfg["nap_after"]                           # napping: head bob + z's
            or idle < 6 or in_window(now, TAIL_BURST)                 # tail sway
            or in_window(now, CAT_BLINK)
            or (mouse.mode == "sit" and mouse.sit_animating(now)))

    def set_active(self, on):
        """Wake/sleep the renderer; the 1 ms timer is held only while awake (always balanced)."""
        if on == self.active:
            return
        (winmm.timeBeginPeriod if on else winmm.timeEndPeriod)(1)
        self.active = on

    def draw_frame(self, now):
        """Render one frame; returns False when nothing changed (identical frames are not pushed)."""
        S = self.state(now)
        sig = self.signature(S)
        changed = sig != self.last_sig
        if changed:
            self.win.show(self.render(S, now), self.x, self.y)
            self.last_sig = sig
        return self.critter.draw(now) or changed

    def tick(self):
        now = time.perf_counter()
        try:
            self.cursor = cursor_pos()
            self.poll(now)
            self.critter.update(now)
            animating = self.animating(now)
            if animating and not self.active:
                self.set_active(True)
                self.next_frame = now
            if self.active and now >= self.next_frame - 0.0015:
                self.static_frames = 0 if self.draw_frame(now) else self.static_frames + 1
                self.next_frame += FRAME                              # fixed deadlines: no drift
                if now - self.next_frame > FRAME:                     # fell behind: resync, don't burst
                    self.next_frame = now + FRAME
                if not animating and self.static_frames >= 2:
                    self.set_active(False)                            # nothing moves: renderer sleeps
            if now - self.last_topmost > 2.0:                         # stay above other topmost windows
                self.last_topmost = now
                for hwnd in (self.hwnd, self.critter.hwnd):
                    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
        except Exception as ex:                                       # keep the pet alive on odd frames
            print("frame error:", ex, file=sys.stderr)
        if self.active:
            # wake at the next frame deadline, plus one input poll midway (~120 Hz input, 60 fps render)
            now = time.perf_counter()
            mid = self.next_frame - FRAME / 2
            target = mid if now < mid - 0.001 else self.next_frame
            self.root.after(max(1, int((target - now) * 1000)), self.tick)
        else:
            self.root.after(IDLE_POLL_MS, self.tick)

def main():
    kernel32.CreateMutexW(None, False, "DeskCat.SingleInstance")
    if kernel32.GetLastError() == 183:                          # ERROR_ALREADY_EXISTS
        return
    app = DeskCat()
    try:
        app.root.mainloop()
    finally:
        app.set_active(False)                                         # release the 1 ms timer


if __name__ == "__main__":
    main()
