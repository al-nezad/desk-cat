"""Renderer scheduling: wake/sleep, one frame, and the tick loop (fixed 60 fps deadlines).

Functions taking `self` receive the DeskCat app; every app method is looked up at call time so the
bench tools can patch app.poll / app.draw_frame / app.render / app.win.show."""
import sys
import time

from . import win32
from .timing import FRAME, IDLE_POLL_MS
from .win32 import HWND_TOPMOST, cursor_pos, user32


def set_active(self, on):
    """Wake/sleep the renderer; the 1 ms timer is held only while awake (always balanced)."""
    if on == self.active:
        return
    (win32.winmm.timeBeginPeriod if on else win32.winmm.timeEndPeriod)(1)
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
