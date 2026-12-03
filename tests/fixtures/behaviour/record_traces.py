"""Record behaviour trace fixtures from the UNCHANGED v1.0.2 desk_cat.pyw.

Usage:  python record_traces.py APP_DIR [OUT]
        APP_DIR: a checkout of v1.0.2 (commit aa4d8db, e.g. `git archive aa4d8db`); its sha256 is stored.
        OUT defaults to traces_v1.0.2.json.gz next to this script (gzip when it ends in .gz).
        Not a test module (no test_ prefix); tests/test_behaviour_traces.py reads its output.

What it does
- Loads desk_cat.pyw by path. Builds DeskCat and Critter with __new__: no Tk window, no mainloop,
  no tick(), no timer period.
- Replaces the Win32 reads the behaviour code uses (user32.GetAsyncKeyState / GetSystemMetrics /
  SetWindowPos, last_input_tick, cursor_pos, password_focused, time.perf_counter) with a scripted
  fake world. No real input is read or injected.
- Settings are never written: APPDATA points to a temp folder, save_cfg raises, and the instance's
  save() is a no-op (on_release after a drag calls it).
- Each scenario runs at 120 Hz like the awake loop: per tick it applies a scripted cat-window action
  (press/drag/release), then poll(now), then critter.update(now); every 2nd tick it calls state(now),
  as draw_frame does at 60 fps.
- Per tick it stores the INPUTS (time, cursor, keys down, last-input tick, password flag, action) and,
  on state ticks, the OUTPUTS: the state(now) dict, the critter physics fields and the behaviour
  fields of DeskCat. A replay feeds the inputs to new code and compares the outputs.
"""
import gzip
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import types
from importlib.machinery import SourceFileLoader

HERE = os.path.dirname(os.path.abspath(__file__))
APP = sys.argv[1] if len(sys.argv) > 1 else r"C:\PC\desk_cat"
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "traces_v1.0.2.json.gz")

os.environ["APPDATA"] = os.path.join(tempfile.gettempdir(), "deskcat_team", "behaviour", "appdata")
sys.dont_write_bytecode = True                       # read-only: no __pycache__ in the repo
sys.path.insert(0, APP)
dc = SourceFileLoader("dc_v102", os.path.join(APP, "desk_cat.pyw")).load_module()


def _blocked(*a, **k):
    raise RuntimeError("settings write blocked in trace recorder")


dc.save_cfg = _blocked

DT = 1 / 120
T0 = 1000.0
APP_FIELDS = ("taps", "next_paw", "last_input", "last_key", "last_move", "click_t", "pet_until", "happy_until",
              "hearts", "last_heart", "sleep_start", "password", "keys_down", "last_mouse")
CRIT_FIELDS = ("px", "py", "vx", "vy", "speed", "face", "ph", "mode", "last_t")


class FakeU32:
    def __init__(self, world):
        self.w = world

    def GetAsyncKeyState(self, vk):
        return 0x8000 if vk in self.w.keys else 0

    def GetSystemMetrics(self, i):
        return dict(zip((76, 77, 78, 79), self.w.vscreen))[i]

    def SetWindowPos(self, *a):
        return 1


def jsonable(v):
    if isinstance(v, (set, frozenset)):
        return sorted(v)
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    return v


class World:
    def __init__(self, cfg=None, vscreen=(0, 0, 1920, 1080), work=(0, 0, 1920, 1040), cursor=(900, 500)):
        self.keys, self.li, self.now, self.cur = set(), 5000, T0, cursor
        self.password, self.vscreen, self.work = False, vscreen, work
        dc.user32 = FakeU32(self)
        dc.last_input_tick = lambda: self.li
        dc.cursor_pos = lambda: self.cur
        dc.password_focused = lambda: self.password
        dc.time = types.SimpleNamespace(perf_counter=lambda: self.now)
        a = dc.DeskCat.__new__(dc.DeskCat)
        a.cfg = {**dc.DEFAULTS, **(cfg or {})}
        a.k = dc.SIZES[a.cfg["size"]]
        w, h = a.win_size()
        L, T, R, B = work
        a.x, a.y = R - w - 20, B - h                   # same as __init__ with x=None (436-437)
        a.clamp_to_screen()
        now = self.now                                 # field init copied from __init__ 442-466
        a.keys_down, a.taps, a.next_paw = set(), [], 1
        a.last_input, a.last_key, a.last_move = now, -9.0, -9.0
        a.last_mouse = self.cur
        a.buttons = {1: False, 2: False}
        a.click_t = a.pet_until = a.happy_until = a.last_heart = -9.0
        a.hearts, a.sleep_start, a.password, a.last_pw_check = [], None, False, 0.0
        a.drag, a.last_sig, a.last_li, a.cursor = None, None, self.li, self.cur
        a.hwnd, a.last_topmost = None, 0.0
        a.save = lambda: None                          # never write settings
        c = dc.Critter.__new__(dc.Critter)             # field init copied from Critter.__init__ 335-339
        c.app = a
        c.px, c.py = c.home()
        c.vx = c.vy = c.speed = 0.0
        c.face, c.ph, c.mode = 1, 0.0, "sit"
        c.last_t = now
        a.critter = c
        self.a, self.c = a, c
        self.init = dict(cfg=jsonable(a.cfg), x=a.x, y=a.y, k=a.k, t0=now, cursor=list(self.cur), li=self.li,
                         vscreen=list(vscreen), work=list(work), crit=[c.px, c.py])
        self.frames = []

    def tick(self, action=None, state=True):
        self.now += DT
        a = self.a
        act = None
        if action:                                     # cat-window event, before the poll (Tk event order)
            act = action
            getattr(a, {"press": "on_press", "drag": "on_drag", "release": "on_release"}[action])(None)
        a.cursor = self.cur
        a.poll(self.now)
        a.critter.update(self.now)
        fr = dict(t=self.now, cur=list(self.cur), keys=sorted(self.keys), li=self.li, pw=self.password, act=act,
                  anim=bool(a.animating(self.now)))
        if state:
            S = a.state(self.now)
            fr["S"] = jsonable(S)
            fr["app"] = {f: jsonable(getattr(a, f)) for f in APP_FIELDS}
            fr["crit"] = {f: getattr(a.critter, f) for f in CRIT_FIELDS}
        self.frames.append(fr)


def run(world, secs, each=None):
    n = int(round(secs / DT))
    for _ in range(n):
        act = each(world) if each else None
        world.tick(action=act, state=len(world.frames) % 2 == 1)


def head_screen(w):
    a = w.a
    return (int(a.x + (dc.HEAD[0] - dc.X0) * a.k), int(a.y + (dc.HEAD[1] - dc.Y0) * a.k))


# ------------------------------------------------------------------ scenarios
def typing(rate, secs, labels):
    def sc():
        w = World()
        run(w, 0.3)
        st = {"i": 0, "next": w.now}

        def each(wd):
            if wd.now + DT >= st["next"]:
                vk = labels[st["i"] % len(labels)]
                st["i"] += 1
                st["next"] += 1 / rate
                wd.keys = set(vk) if isinstance(vk, tuple) else {vk}
                wd.li += 1
            elif wd.keys and wd.now + DT >= st["next"] - 0.45 / rate:
                wd.keys = set()
                wd.li += 1
        run(w, secs, each)
        run(w, 1.5)
        return w
    return sc


TEXT = [0x48, 0x45, 0x4C, 0x4C, 0x4F, 0x20, 0x57, 0x31, 0x32, (0xA0, 0x41), 0xBE, 0x0D, 0x08, 0x5A]


def sc_mouse_chase():
    w = World()
    run(w, 0.3)
    pts = [(900, 500), (700, 450), (500, 600), (800, 800), (1200, 700)]
    st = {"i": 0}

    def each(wd):
        i = st["i"]
        st["i"] += 1
        seg = (i // 60) % (len(pts) - 1)
        f = (i % 60) / 60
        (x0, y0), (x1, y1) = pts[seg], pts[seg + 1]
        wd.cur = (int(x0 + (x1 - x0) * f), int(y0 + (y1 - y0) * f))
        wd.li += 1
    run(w, 2.5, each)
    run(w, 4.0)
    return w


def sc_far_chase():
    w = World(vscreen=(-1920, 0, 3840, 1080))
    run(w, 0.3)
    st = {"i": 0}

    def each(wd):
        st["i"] += 1
        wd.cur = (-1500 + (st["i"] % 2) * 2, 300)
        wd.li += 1
    run(w, 2.5, each)
    run(w, 4.5)
    return w


def sc_clicks():
    w = World()
    run(w, 0.5)

    def press(vk, secs):
        w.keys.add(vk); w.li += 1; run(w, secs)
        w.keys.discard(vk); w.li += 1; run(w, 0.4)
    press(1, 0.09)                          # stationary left click elsewhere
    w.li += 2; run(w, 0.4)                  # click entirely between two polls
    press(2, 0.12)                          # right click
    w.li += 1; run(w, 0.3)                  # wheel notch
    w.cur = (1919, 300); w.li += 1          # cursor to the right edge (a real move) ...
    run(w, 2.0)
    run(w, 0.5, lambda wd: setattr(wd, "li", wd.li + 1))   # ... then pushed against it
    run(w, 1.0)
    return w


def sc_petting():
    w = World()
    run(w, 0.5)
    hx, hy = head_screen(w)
    w.cur = (hx - 120, hy); w.li += 1
    run(w, 0.1)
    st = {"i": 0}

    def sweep(wd):                          # one straight pass over the head
        wd.cur = (wd.cur[0] + 10, hy); wd.li += 1
    run(w, 0.2, sweep)
    run(w, 1.0)

    def wiggle(wd):                         # wiggle for 2 s
        st["i"] += 1
        wd.cur = (hx + (6 if st["i"] % 2 else -6), hy); wd.li += 1
    run(w, 2.0, wiggle)
    run(w, 1.0)
    # plain click on the cat: press, VK1 down, release, VK1 up
    w.keys.add(1); w.li += 1
    w.tick(action="press", state=len(w.frames) % 2 == 1)
    run(w, 0.08)
    w.keys.discard(1); w.li += 1
    w.tick(action="release", state=len(w.frames) % 2 == 1)
    run(w, 2.0)
    return w


def sc_drag():
    w = World()
    run(w, 0.5)
    a = w.a
    w.cur = (int(a.x + 100), int(a.y + 100)); w.li += 1
    run(w, 0.1)
    w.keys.add(1); w.li += 1
    w.tick(action="press", state=len(w.frames) % 2 == 1)

    def drag(wd):
        wd.cur = (wd.cur[0] - 10, wd.cur[1] - 2); wd.li += 1
        return "drag"
    run(w, 0.35, drag)
    w.keys.discard(1); w.li += 1
    w.tick(action="release", state=len(w.frames) % 2 == 1)
    run(w, 3.5)
    return w


def sc_nap():
    w = World(cfg={"nap_after": 15})
    run(w, 0.3)
    w.keys = {0x41}; w.li += 1; run(w, 0.1); w.keys = set(); w.li += 1
    run(w, 17.0)                            # falls asleep at 15 s idle
    w.keys = {0x42}; w.li += 1; run(w, 0.1); w.keys = set(); w.li += 1   # wakes on a key
    run(w, 3.0)
    run(w, 14.0)                            # asleep again, then wake by mouse
    w.cur = (w.cur[0] + 40, w.cur[1]); w.li += 1
    run(w, 2.0)
    return w


def sc_password():
    w = World()
    run(w, 0.4)
    w.password = True
    run(w, 0.4)
    st = {"i": 0}

    def each(wd):
        st["i"] += 1
        if st["i"] % 20 == 1:
            wd.keys = {0x50 + (st["i"] // 20) % 5}; wd.li += 1
        elif st["i"] % 20 == 8:
            wd.keys = set(); wd.li += 1
    run(w, 1.5, each)
    w.password = False
    run(w, 1.5, each)
    run(w, 1.0)
    return w


def sc_slow_mouse():
    w = World()
    run(w, 0.3)

    def each(wd):
        wd.cur = (wd.cur[0] + 1, wd.cur[1]); wd.li += 1
    run(w, 2.0, each)

    def diag(wd):
        wd.cur = (wd.cur[0] + 1, wd.cur[1] + 1); wd.li += 1
    run(w, 1.0, diag)
    run(w, 2.0)
    return w


def sc_edges():
    w = World()
    run(w, 0.3)
    st = {"i": 0}

    def bottom(wd):
        st["i"] += 1
        wd.cur = (600 + (st["i"] % 3), 1070); wd.li += 1
    run(w, 1.5, bottom)

    def right(wd):
        st["i"] += 1
        wd.cur = (1915 - (st["i"] % 3), 500); wd.li += 1
    run(w, 1.5, right)
    run(w, 3.0)
    return w


def sc_mixed():
    """Typing while the mouse moves, chord, held key, double click hop restart."""
    w = World(cfg={"size": "Small", "letters": False})
    run(w, 0.3)
    st = {"i": 0}

    def each(wd):
        st["i"] += 1
        i = st["i"]
        wd.cur = (900 + i * 2, 500 + (i % 7)); wd.li += 1
        if i % 15 == 1:
            wd.keys = {0x41 + i % 26, 0x30 + i % 10} if i % 45 == 1 else {0x41 + i % 26}
        elif i % 15 == 6:
            wd.keys = set()
    run(w, 2.0, each)
    w.keys = {0x57}; w.li += 1; run(w, 1.5); w.keys = set(); w.li += 1   # held key
    run(w, 0.3)
    for _ in range(2):                                            # double click
        w.keys.add(1); w.li += 1; run(w, 0.05); w.keys.discard(1); w.li += 1; run(w, 0.1)
    run(w, 1.0)
    return w


SCENARIOS = {
    "typing_6ps": typing(6, 3.0, TEXT),
    "typing_15ps": typing(15, 2.0, TEXT),
    "mouse_chase": sc_mouse_chase,
    "far_chase_left_monitor": sc_far_chase,
    "clicks_wheel_edge": sc_clicks,
    "petting": sc_petting,
    "drag_cat": sc_drag,
    "nap_wake": sc_nap,
    "password": sc_password,
    "slow_mouse": sc_slow_mouse,
    "edges": sc_edges,
    "mixed": sc_mixed,
}


def source_id():
    digest = {n: hashlib.sha256(open(os.path.join(APP, n), "rb").read()).hexdigest()
              for n in ("desk_cat.pyw", "catart.py")}
    try:
        commit = subprocess.run(["git", "-C", APP, "rev-parse", "HEAD"], capture_output=True, text=True,
                                timeout=10).stdout.strip()
    except Exception:
        commit = None
    return digest, commit


def main():
    digest, commit = source_id()
    out = dict(meta=dict(source=APP, version="v1.0.2", commit=commit, sha256=digest, dt=DT, app_fields=APP_FIELDS, crit_fields=CRIT_FIELDS,
                         head=list(dc.HEAD), x0y0=[dc.X0, dc.Y0], crit_scale=dc.CRIT_SCALE),
               scenarios={})
    for name, fn in SCENARIOS.items():
        w = fn()
        out["scenarios"][name] = dict(init=w.init, frames=w.frames)
        n_state = sum(1 for f in w.frames if "S" in f)
        print(f"{name:26s} ticks {len(w.frames):5d}  state frames {n_state:5d}")
    opener = gzip.open if OUT.endswith(".gz") else open
    with opener(OUT, "wt", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    print("wrote", OUT, os.path.getsize(OUT), "bytes")


if __name__ == "__main__":
    main()
