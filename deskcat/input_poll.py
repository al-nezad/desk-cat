"""Polling input: key down-edges (GetLastInputInfo-gated GetAsyncKeyState scan), quick taps,
mouse movement/petting edge, button clicks and the periodic password check.

`poll(self, now)` receives the DeskCat app (moved verbatim from DeskCat.poll)."""
import math

from .geometry import HEAD
from .privacy import password_focused
from .win32 import last_input_tick, user32

KEY_LABEL = {**{v: chr(v) for v in range(0x30, 0x3A)}, **{v: chr(v) for v in range(0x41, 0x5B)},
             **{v: str(v - 0x60) for v in range(0x60, 0x6A)}}
POLL_VKS = [v for v in range(0x08, 0xFF) if v not in (0x10, 0x11, 0x12, 0x15, 0x19)]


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
