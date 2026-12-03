"""Shared harness for the behaviour tests (owner: Behaviour; no TestCase here).

- Host: the DeskCat attributes and methods behaviour/critter use, without Tk or Win32.
- LegacyPoll: the v1.0.2 polling rules (desk_cat.pyw 592-628) producing InputEvents, to replay the
  traces recorded from v1.0.2.
- FixtureApi: a PollInputSource api facade driven by a recorded trace (keys, last-input tick, cursor,
  password focus), so the real input_poll.PollInputSource can replay the same traces.
- Sim: drives a Host on a virtual clock at 120 Hz with state() every 2nd tick (the 60 fps renderer).
"""
import gzip
import json
import os

from tests import helpers  # noqa: F401  (isolation first)
from deskcat import behaviour as B
from deskcat import critter as C
from deskcat.contracts import InputEvent
from deskcat.geometry import HEAD, RH, RW, X0, Y0

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "behaviour",
                       "traces_v1.0.2.json.gz")
DT = 1 / 120
SIZES = {"Big": 0.35, "Normal": 0.24, "Small": 0.18, "Mini": 0.13}
DEFAULTS = dict(coat="pepper", size="Normal", desk="classic", letters=True, green=False, x=None, y=None,
                nap_after=45)
WORK = (0, 0, 1920, 1040)                       # one 1920x1080 monitor, 40 px taskbar


def Ev(kind, t=0.0, label=None, pos=None, button=0, on=False, guessed=False):
    return InputEvent(kind, t, label=label, pos=pos, button=button, on=on, guessed=guessed)


_DATA = None


def load_fixture():
    global _DATA
    if _DATA is None:
        with gzip.open(FIXTURE, "rt", encoding="utf-8") as f:
            _DATA = json.load(f)
    return _DATA


def jsonable(v):
    if isinstance(v, (set, frozenset)):
        return sorted(v)
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    return v


def one_monitor(x, y):
    return WORK


def two_monitors(x, y):                         # a second monitor at negative x (nearest-monitor rule)
    return (-1920, 0, 0, 1080) if x < 0 else WORK


class FakeWin:
    def __init__(self):
        self.pushed = []

    def show(self, img, x, y):
        self.pushed.append((img, x, y))


# ------------------------------------------------------------------ host
class Host:
    """What DeskCat keeps for behaviour/critter, with the cat-window handlers of app.py."""

    def __init__(self, cfg=None, tuning=None, motion=None, x=None, y=None, cursor=(900, 500), now=1000.0,
                 bounds=None, vscreen=(0, 0, 1920, 1080), wall=None, input=None):
        self.cfg = {**DEFAULTS, **(cfg or {})}
        self.k = SIZES[self.cfg["size"]]
        self.vscreen = vscreen
        w, h = self.win_size()
        self.x = WORK[2] - w - 20 if x is None else x
        self.y = WORK[3] - h if y is None else y
        if tuning is not None:
            self.tuning = tuning
        self.drag = None
        self.cursor = cursor
        self.input = input
        B.init_fields(self, now, cursor, wall)
        self.critter = C.Critter(self, now, motion or C.MOTION, bounds, FakeWin())

    # the DeskCat facade behaviour calls through the host
    def win_size(self):
        return int(RW * self.k), int(RH * self.k)

    def to_reel(self, sx, sy):
        return X0 + (sx - self.x) / self.k, Y0 + (sy - self.y) / self.k

    def wag(self, now, idle):
        return B.wag(self, now, idle)

    def spawn_heart(self, now):
        return B.spawn_heart(self, now)

    def clamp_to_screen(self):
        w, h = self.win_size()
        vx, vy, vw, vh = self.vscreen
        self.x = max(vx - w // 2, min(self.x, vx + vw - w // 2))
        self.y = max(vy, min(self.y, vy + vh - h // 3))

    def on_press(self):
        mx, my = self.cursor
        self.drag = (mx - self.x, my - self.y, mx, my, False)

    def on_drag(self):
        if not self.drag:
            return
        ox, oy, sx, sy, moved = self.drag
        mx, my = self.cursor
        if moved or abs(mx - sx) + abs(my - sy) > 4:
            self.x, self.y = mx - ox, my - oy
            self.drag = (ox, oy, sx, sy, True)

    def on_release(self, now):
        if self.drag and not self.drag[4]:
            B.cat_clicked(self, now)
        elif self.drag:
            self.clamp_to_screen()
        self.drag = None


def head_screen(h):
    return (int(h.x + (HEAD[0] - X0) * h.k), int(h.y + (HEAD[1] - Y0) * h.k))


# ------------------------------------------------------------------ v1.0.2 polling rules as events
KEY_LABEL = {**{v: chr(v) for v in range(0x30, 0x3A)}, **{v: chr(v) for v in range(0x41, 0x5B)},
             **{v: str(v - 0x60) for v in range(0x60, 0x6A)}}
POLL_VKS = [v for v in range(0x08, 0xFF) if v not in (0x10, 0x11, 0x12, 0x15, 0x19)]


class LegacyPoll:
    def __init__(self, li, cursor):
        self.last_li, self.keys_down, self.last_mouse = li, set(), tuple(cursor)
        self.buttons, self.last_pw_check = {1: False, 2: False}, 0.0

    def drain(self, now, keys, li, cursor, pw):
        evs = []
        cursor = tuple(cursor)
        if li != self.last_li or self.keys_down:
            self.last_li = li
            down = set(vk for vk in POLL_VKS if vk in keys)
            new = down - self.keys_down
            released = self.keys_down - down
            for vk in new:
                evs.append(Ev(B.KEY_DOWN, now, KEY_LABEL.get(vk)))
            if (not new and not released and not down and cursor == self.last_mouse
                    and not any(v in keys for v in (1, 2, 4))):
                evs.append(Ev(B.KEY_DOWN, now, None, guessed=True))
            self.keys_down = down
        if abs(cursor[0] - self.last_mouse[0]) + abs(cursor[1] - self.last_mouse[1]) > 1:
            evs.append(Ev(B.MOVE, now, pos=cursor))
        self.last_mouse = cursor
        for b in (1, 2):
            state = b in keys
            if state and not self.buttons[b]:
                evs.append(Ev(B.BUTTON_DOWN, now, button=b))
            self.buttons[b] = state
        if now - self.last_pw_check > 0.3:
            evs.append(Ev(B.PASSWORD, now, on=pw))
            self.last_pw_check = now
        return evs


class FixtureApi:
    """input_poll api facade over a recorded trace. Bit 0 ("pressed since the last call") is set for a
    VK that went down at some tick since that VK was last queried."""

    def __init__(self, init):
        self.keys, self.li, self.cur, self.pw = set(), init["li"], tuple(init["cursor"]), False
        self.recent = set()

    def set_frame(self, f):
        keys = set(f["keys"])
        self.recent |= keys - self.keys
        self.keys, self.li, self.cur, self.pw = keys, f["li"], tuple(f["cur"]), f["pw"]

    def get_async_key_state(self, vk):
        s = (0x8000 if vk in self.keys else 0) | (1 if vk in self.recent else 0)
        self.recent.discard(vk)
        return s

    def last_input_tick(self):
        return self.li

    def cursor_pos(self):
        return self.cur

    def password_focused(self):
        return self.pw


# ------------------------------------------------------------------ virtual-clock driver
class Sim:
    def __init__(self, host, now=1000.0):
        self.h, self.now, self.n = host, now, 0
        self.S, self.frames = None, []
        self.anchor = tuple(host.cursor)                # PointerPoller's last registered move

    def tick(self, events=(), cursor=None, state=None):
        """events: InputEvents (t=0 is replaced by now). A new cursor emits a move event the way Input's
        PointerPoller does: 2 px (Manhattan) or more from the last registered move."""
        self.now += DT
        self.n += 1
        h = self.h
        evs = [e if e.t else Ev(e.kind, self.now, e.label, e.pos, e.button, e.on, e.guessed) for e in events]
        if cursor is not None:
            cursor = tuple(cursor)
            if abs(cursor[0] - self.anchor[0]) + abs(cursor[1] - self.anchor[1]) >= 2:
                evs.append(Ev(B.MOVE, self.now, pos=cursor))
                self.anchor = cursor
            h.cursor = cursor
        B.step(h, self.now, evs, h.cursor)
        h.critter.update(self.now)
        if state if state is not None else self.n % 2 == 0:
            self.S = B.state(h, self.now)
            self.frames.append((self.now, self.S))
        return self.S

    def run(self, secs, each=None):
        for _ in range(int(round(secs / DT))):
            ev, cur = each(self) if each else ((), None)
            self.tick(ev, cur)
