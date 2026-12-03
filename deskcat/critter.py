"""The animal mouse: chase/return physics, pose, hop and sprite push.

Physics, pose and hop are pure (no Win32, no Tk) and take everything from the host app
(contracts' CritterHost fields: k, x, y, last_move, drag, cursor, click_t) and from two injected
callables:
- `bounds(x, y) -> (left, top, right, bottom)`: work area of the monitor at (or nearest to) a point,
  i.e. win32.work_area_for_point. None disables the on-screen clamp.
- `win`: the click-through LayeredWindow the sprite is pushed to (`win.show(img, x, y)`). The app creates
  it and passes it in; if it is None and the app has a Tk root, `make_window` creates it here, as v1.0.2 did.

Motion profiles:
- LEGACY_MOTION reproduces v1.0.2 bit for bit (tests/test_behaviour_traces.py replays traces recorded
  from the unchanged v1.0.2).
- MOTION (default, user-approved 2026-12-03): critically damped approach (no overshoot or turn-back at
  home), a brake that makes overshoot impossible, no sliding in the sitting pose, and an on-screen clamp
  of the chase target and home.

Sprites come from mouse_art.render_mouse (Graphics; incl. the approved 1-px wider running sprite and
its x offset `xoff`).
"""
import math
import time
import tkinter as tk
from dataclasses import dataclass

from . import win32
from .geometry import CRIT, CRIT_SCALE, X0, Y0
from .mouse_art import render_mouse
from .timing import MOUSE_BLINK, MOUSE_EAR, MOUSE_SNIFF, in_window

FEET = 172                     # feet rest at y=172 of the CRIT x CRIT canvas
HOME_REEL = (205, 1440)        # just left of the keyboard, in reel space
CHASE_FOR = 1.4                # s after the last cursor move
HOP_T, HOP_H = 0.35, 0.2       # hop duration (s) and height (x side)


@dataclass(frozen=True)
class Motion:
    gain: float                # target speed = gain * distance (px/s per px)
    accel: float               # velocity easing rate (1/s): v += (want - v) * (1 - exp(-dt*accel))
    vmax: float                # px/s
    run_on: float              # pose -> "run" above this speed
    sit_below: float           # pose -> "sit" below this speed
    snap_dist: float           # home snap radius (px), only when not chasing
    snap_speed: float          # ... and below this speed
    face_min_vx: float         # facing follows vx only above this |vx|
    brake: float = 0.0         # >0: velocity toward the target is capped at brake*dist (no overshoot)
    sit_still: bool = False    # True: a sitting mouse never slides; it stays put until the target is more than
    leave_dist: float = 0.0    # ... this many sides away while chasing (snap_dist when going home), then runs
    settle: bool = False       # True: while chasing, stop dead once within 1 px and slow
    clamp: bool = False        # True: keep target and home inside the monitor work area


LEGACY_MOTION = Motion(gain=7.0, accel=10.0, vmax=1700.0, run_on=60, sit_below=25, snap_dist=3, snap_speed=40,
                       face_min_vx=30)
# zeta = sqrt(accel / (4 * gain)) = 1 (critically damped), natural frequency sqrt(accel*gain) = 14 rad/s
# (v1.0.2: zeta 0.60, 8.37 rad/s). Same gain as v1.0.2, so the mouse trails a moving cursor by about as
# much as before; it starts faster. A continuous approach has |v|/dist -> 14 from below, so brake=14 only
# acts when the mouse arrives faster than it could settle (e.g. the cursor stopped right in front of it).
# leave_dist 0.15 side (8 px at Normal): a cursor creeping slower than about 8 px/s makes the mouse sit,
# then scoot in a short dash, instead of flickering between the sit and run sprites every few frames.
MOTION = Motion(gain=7.0, accel=28.0, vmax=1700.0, run_on=12, sit_below=6, snap_dist=2, snap_speed=40,
                face_min_vx=30, brake=14.0, sit_still=True, leave_dist=0.15, settle=True, clamp=True)


def make_window(root):
    """The click-through, no-activate, topmost layered window of v1.0.2 (critter.py 323-334).
    Returns (toplevel, hwnd, LayeredWindow)."""
    top = tk.Toplevel(root)
    top.overrideredirect(True)
    top.geometry("4x4+0+0")
    top.update_idletasks()
    u = win32.user32
    hwnd = u.GetParent(top.winfo_id()) or top.winfo_id()
    ex = u.GetWindowLongPtrW(hwnd, win32.GWL_EXSTYLE)
    ex = (ex | win32.WS_EX_LAYERED | win32.WS_EX_TOOLWINDOW | win32.WS_EX_TOPMOST | win32.WS_EX_TRANSPARENT
          | win32.WS_EX_NOACTIVATE) & ~win32.WS_EX_APPWINDOW
    u.SetWindowLongPtrW(hwnd, win32.GWL_EXSTYLE, ex)
    return top, hwnd, win32.LayeredWindow(hwnd)


class Critter:
    """A real little mouse. Sits by the keyboard facing you, chases your cursor while you use the
    mouse, runs home when you stop."""

    # class defaults, so a Critter made with __new__ (bench and preview tests) still works
    motion, bounds, win, top, hwnd, xoff = MOTION, None, None, None, None, 0

    def __init__(self, app, now=None, motion=MOTION, bounds=None, win=None):
        self.app = app
        self.motion = motion
        self.bounds = bounds
        self.top = None
        if win is None and getattr(app, "root", None) is not None:
            self.top, _, win = make_window(app.root)
        self.win = win
        self.hwnd = getattr(win, "hwnd", None)        # the scheduler re-asserts topmost through critter.hwnd
        self.px, self.py = self.home()
        self.vx = self.vy = self.speed = 0.0
        self.face, self.ph, self.mode = 1, 0.0, "sit"
        self.last_t = time.perf_counter() if now is None else now
        self.img, self.sig, self.shown, self.xoff = None, None, None, 0

    # ------------------------------------------------------------ geometry
    def kc(self):
        return self.app.k * CRIT_SCALE

    def side(self):
        return max(8, int(CRIT * self.kc()))

    def raw_home(self):                               # just left of the keyboard
        a = self.app
        return a.x + (HOME_REEL[0] - X0) * a.k, a.y + (HOME_REEL[1] - Y0) * a.k

    def home(self):
        hx, hy = self.raw_home()
        if self.motion.clamp and self.bounds is not None:
            return self.clamp(hx, hy, (hx, hy))
        return hx, hy

    def clamp(self, x, y, ref):
        """Keep the whole sprite (incl. a hop) inside the work area of the monitor at `ref`."""
        l, t, r, b = self.bounds(int(ref[0]), int(ref[1]))
        s = self.side()
        half, top = s / 2, s * (FEET / CRIT + HOP_H)
        return max(l + half, min(x, r - half)), max(t + top, min(y, b))

    def center(self):
        return self.px, self.py - self.side() * 0.45

    def target(self, now):
        """(chasing, tx, ty)."""
        a = self.app
        chasing = now - a.last_move < CHASE_FOR and not a.drag
        if chasing:
            s = self.side()
            mx, my = a.cursor
            tx, ty = mx + s * 0.45, my + s * 1.05     # trot along just below-right of the pointer
            if self.motion.clamp and self.bounds is not None:
                tx, ty = self.clamp(tx, ty, (mx, my))
            return True, tx, ty
        tx, ty = self.home()
        return False, tx, ty

    # ------------------------------------------------------------ physics
    def update(self, now):
        m = self.motion
        dt = min(0.05, max(0.001, now - self.last_t))
        self.last_t = now
        s = self.side()
        chasing, tx, ty = self.target(now)
        dx, dy = tx - self.px, ty - self.py
        dist = math.hypot(dx, dy)
        if not chasing and dist < m.snap_dist and self.speed < m.snap_speed:
            self.px, self.py, self.vx, self.vy = tx, ty, 0.0, 0.0   # settled at home (follows the cat)
        elif m.settle and chasing and dist < 1.0 and self.speed < m.sit_below:
            self.vx = self.vy = 0.0                                 # arrived beside the pointer
        elif m.sit_still and self.mode == "sit" and not self._away(chasing, dist, s):
            self.vx = self.vy = 0.0                                 # sitting: stay put, no slide
        else:
            if m.sit_still and self.mode == "sit":
                self.mode = "run"                                   # get up and go
            want = min(m.vmax, dist * m.gain) / dist if dist > 0.5 else 0.0
            f = 1 - math.exp(-dt * m.accel)
            self.vx += (dx * want - self.vx) * f
            self.vy += (dy * want - self.vy) * f
            if m.brake and dist > 0:
                toward = (self.vx * dx + self.vy * dy) / dist
                cap = m.brake * dist
                if toward > cap:                                    # can't stop in time: shed the excess
                    cut = (toward - cap) / dist
                    self.vx -= dx * cut
                    self.vy -= dy * cut
            self.px += self.vx * dt
            self.py += self.vy * dt
        self.speed = math.hypot(self.vx, self.vy)
        if self.speed > m.run_on:
            self.mode = "run"
        elif self.speed < m.sit_below and not (m.sit_still and self.mode == "run" and self._away(chasing, dist, s)):
            self.mode = "sit"
        if abs(self.vx) > m.face_min_vx:
            self.face = 1 if self.vx > 0 else -1
        self.ph += self.speed * dt / max(4.0, s * 0.11)

    def _away(self, chasing, dist, s):
        """sit_still: is the target far enough to get up (or, running, to keep running while slow)?"""
        return dist > (self.motion.leave_dist * s if chasing else self.motion.snap_dist)

    def snap_home(self, now):
        """Unhide / resume: sit at home at once, no run."""
        self.px, self.py = self.home()
        self.vx = self.vy = self.speed = 0.0
        self.mode, self.last_t = "sit", now

    # ------------------------------------------------------------ animation
    def hop(self, now):
        """Hop height in px (v1.0.2 draw 391-392)."""
        age = now - self.app.click_t
        return math.sin(math.pi * age / HOP_T) * self.side() * HOP_H if 0 <= age < HOP_T else 0.0

    @staticmethod
    def sit_animating(now):
        return in_window(now, MOUSE_BLINK) or in_window(now, MOUSE_SNIFF) or in_window(now, MOUSE_EAR)

    def animating(self, now):
        """The critter part of DeskCat.animating (v1.0.2 804-805, 810)."""
        a = self.app
        return bool(self.speed > 1 or now - a.last_move < 1.5 or now - a.click_t < 0.4
                    or (self.mode == "sit" and self.sit_animating(now)))

    def draw(self, now):
        """Re-render the sprite only when its pose changed; push only when image or position changed."""
        s, kc = self.side(), self.kc()
        hop = self.hop(now)
        if self.mode == "sit":
            blink = in_window(now, MOUSE_BLINK)
            sniff = round(1.5 * math.sin(now * 11)) if in_window(now, MOUSE_SNIFF) else 0
            ear = 2 if in_window(now, MOUSE_EAR) else 0
            sig = ("sit", blink, sniff, ear, kc)
        else:
            sig = ("run", round(self.ph * 6), self.face, kc)
        if sig != self.sig:
            if self.mode == "sit":
                self.img, self.xoff = render_mouse("sit", blink, sniff, ear, 0.0, 1, kc, s)
            else:
                self.img, self.xoff = render_mouse("run", False, 0, 0, self.ph, self.face, kc, s)
            self.sig = sig
            self.shown = None
        pos = (int(self.px - s / 2) + self.xoff, int(self.py - s * FEET / CRIT - hop))
        if pos == self.shown:
            return False
        self.win.show(self.img, *pos)
        self.shown = pos
        return True
