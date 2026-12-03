"""Polled input (owner: Input & Privacy).

New (Phase 3):
- `PointerPoller`: what both backends poll on the Tk thread: activity (GetLastInputInfo), cursor
  moves, mouse-button presses and the periodic password check.
- `KeyScanner`: polling key detection, used by `PollInputSource` (the "poll" backend and the
  automatic fallback of the "raw" backend in input_raw.py).
- `PollInputSource`: implements contracts.InputSource.
- `apply_events_legacy(app, events, now)`: applies InputEvents to today's DeskCat fields, so
  `DeskCat.poll` can switch to an InputSource in one line.
- `poll(self, now)`: the old function, kept unchanged in behaviour until app.py is rewired.

Fixes against the old poll (report 05):
- B1 (clicks make the cat type) and B2 (paw flutter when the cursor is pushed against a screen
  edge): the old "quick tap" guess counted any unexplained input as a key. It is gone. A key that
  went down and up between two scans is recognised only from positive evidence: bit 0 of
  GetAsyncKeyState ("pressed since the last call") on that key's VK. Mouse buttons, the wheel and
  edge pushes never set a keyboard VK's bit, so they cannot tap; they give "activity" (and
  "button_down" for clicks). Bit 0 is documented as unreliable (another program may consume it);
  then only a key held for less than one poll interval is lost, never a false tap added. Each VK
  is rate-limited (QUICK_MIN_GAP) and at most MAX_QUICK such taps are accepted per scan.
- B3 (slow mouse movement invisible): a move is registered when the cursor is MOVE_THRESHOLD px
  (Manhattan) from the position of the last registered move, not from the previous poll, so 1 px
  per poll still registers every 2 polls.

All Win32 access of the new classes goes through an injectable facade (`api`) with
get_async_key_state(vk), last_input_tick(), cursor_pos() and password_focused().
"""
import math

from . import privacy, win32
from .contracts import InputEvent
from .geometry import HEAD

KEY_LABEL = privacy.KEY_LABEL                       # kept for importers of the old name
POLL_VKS = tuple(v for v in range(0x08, 0xFF) if v not in (0x10, 0x11, 0x12, 0x15, 0x19))
BUTTON_VKS = ((1, 0x01), (2, 0x02))                 # (InputEvent.button, VK): left, right (physical)
DOWN, RECENT = 0x8000, 0x0001                       # GetAsyncKeyState bits
MOVE_THRESHOLD = 2                                  # px, Manhattan distance from the last registered move
PASSWORD_INTERVAL = 0.3                             # s, periodic focus check (plus one on every key press)
QUICK_MIN_GAP = 0.06                                # s, minimum spacing of bit-0 taps on the same VK
MAX_QUICK = 4                                       # bit-0 taps accepted per scan
TAP_KEEP, TAP_MAX = 0.8, 6                          # app.taps pruning, as before


class SystemApi:
    """Default facade: real Win32 through module attributes (looked up at call time)."""

    @staticmethod
    def get_async_key_state(vk):
        return win32.user32.GetAsyncKeyState(vk) & 0xFFFF

    @staticmethod
    def last_input_tick():
        return win32.last_input_tick()

    @staticmethod
    def cursor_pos():
        return win32.cursor_pos()

    @staticmethod
    def password_focused():
        return privacy.password_focused()


def safe_password_focused(api):
    """Password check that fails closed: an error counts as 'password focused' (no labels)."""
    try:
        return bool(api.password_focused())
    except Exception:
        return True


class PointerPoller:
    """Activity, moves, buttons and the periodic password check. Tk thread only."""

    def __init__(self, api, move_threshold=MOVE_THRESHOLD):
        self.api = api
        self.move_threshold = move_threshold
        self.anchor = None
        self.last_li = None
        self.buttons = {b: False for b, _ in BUTTON_VKS}
        self.password = False
        self.last_pw_check = -1e9

    @property
    def primed(self):
        return self.last_li is not None

    def prime(self, now, cursor):
        """Forget old state: no move, click or activity is reported for what happened before now."""
        self.anchor = (int(cursor[0]), int(cursor[1]))
        self.last_li = self.api.last_input_tick()
        for b, vk in BUTTON_VKS:
            self.buttons[b] = bool(self.api.get_async_key_state(vk) & DOWN)   # also clears bit 0
        self.last_pw_check = -1e9

    def read_activity(self):
        """True if GetLastInputInfo changed since the last call (any key, button, wheel, move...)."""
        li = self.api.last_input_tick()
        changed = li != self.last_li
        self.last_li = li
        return changed

    def poll(self, now, cursor, activity):
        out = []
        if activity:
            out.append(InputEvent("activity", now))
        cursor = (int(cursor[0]), int(cursor[1]))
        if self.anchor is None:
            self.anchor = cursor
        elif abs(cursor[0] - self.anchor[0]) + abs(cursor[1] - self.anchor[1]) >= self.move_threshold:
            out.append(InputEvent("move", now, pos=cursor))
            self.anchor = cursor
        for b, vk in BUTTON_VKS:
            s = self.api.get_async_key_state(vk)
            down = bool(s & DOWN)
            if (s & RECENT) or (down and not self.buttons[b]):   # bit 0 also catches a click between polls
                out.append(InputEvent("button_down", now, pos=cursor, button=b))
            self.buttons[b] = down
        if now - self.last_pw_check >= PASSWORD_INTERVAL:
            self.last_pw_check = now
            out.extend(self.set_password(safe_password_focused(self.api), now))
        return out

    def set_password(self, on, t):
        """Record the password state; returns [password event] when it changed."""
        if on == self.password:
            return []
        self.password = on
        return [InputEvent("password", t, on=on)]


class KeyScanner:
    """Key-down detection by polling GetAsyncKeyState. Tk thread only."""

    def __init__(self, api):
        self.api = api
        self.keys_down = set()
        self.last_quick = {}

    def prime(self):
        """Read every VK once: clears stale bit-0 flags; keys already held never tap."""
        self.keys_down = {vk for vk in POLL_VKS if self.api.get_async_key_state(vk) & DOWN}
        self.last_quick.clear()

    def scan(self, now):
        """Returns [(vk, guessed)] for keys pressed since the last scan, in VK order."""
        down, recent = set(), []
        for vk in POLL_VKS:
            s = self.api.get_async_key_state(vk)
            if s & DOWN:
                down.add(vk)
            elif s & RECENT:
                recent.append(vk)
        hits = [(vk, False) for vk in POLL_VKS if vk in down and vk not in self.keys_down]
        quick = 0
        for vk in recent:                     # went down and up between two scans
            if vk in self.keys_down or quick >= MAX_QUICK:
                continue                      # a release of a held key is not a press
            if now - self.last_quick.get(vk, -1e9) < QUICK_MIN_GAP:
                continue
            self.last_quick[vk] = now
            hits.append((vk, True))
            quick += 1
        self.keys_down = down
        return hits


class PollInputSource:
    """The "poll" backend (contracts.InputSource): everything polled on the Tk thread, once per tick.

    Construction has no side effects. If `drain` is called before `start`, the first call primes
    the state and returns no events.
    """

    def __init__(self, api=None, move_threshold=MOVE_THRESHOLD):
        self.api = api if api is not None else SystemApi()
        self.pointer = PointerPoller(self.api, move_threshold)
        self.keys = KeyScanner(self.api)
        self.labels_enabled = True            # "Show key letters"; written by the Tk thread
        self.failure = None                   # set by input_raw.start_input_source when raw fell back
        self.active_backend = "poll"

    def start(self, wake):
        """Polling needs no thread and never calls `wake`. Always succeeds."""
        self.resync(None, self.api.cursor_pos())
        return True

    def resync(self, now, cursor):
        """Resume/unhide: held keys and old clicks do not replay."""
        self.keys.prime()
        self.pointer.prime(now, cursor)

    def drain(self, now, cursor):
        if not self.pointer.primed:
            self.resync(now, cursor)
            return []
        activity = self.pointer.read_activity()
        out = []
        if activity or self.keys.keys_down:   # GetLastInputInfo gating, as before
            hits = self.keys.scan(now)
            if hits:
                pw = safe_password_focused(self.api)            # checked at key time
                out.extend(self.pointer.set_password(pw, now))
                for vk, guessed in hits:
                    label = privacy.redact(privacy.label_for(vk), self.labels_enabled, pw)
                    out.append(InputEvent("key_down", now, label=label, guessed=guessed))
        out.extend(self.pointer.poll(now, cursor, activity))
        return out

    def stop(self):
        pass


def apply_events_legacy(app, events, now):
    """Apply InputEvents to today's DeskCat fields (what the old poll wrote).

    key_down    -> taps (time, paw, label), paw alternation, last_key, last_input
    activity    -> last_input only (wheel and other input wake the cat without a tap)
    move        -> last_move, last_input; over the head and not dragging: petting + heart
    button_down -> click_t, last_input
    password    -> password, last_pw_check
    Taps are pruned exactly as before (younger than 0.8 s, at most 6).
    """
    for ev in events:
        k = ev.kind
        if k == "key_down":
            app.taps.append((now, app.next_paw, ev.label))
            app.next_paw ^= 1
            app.last_key = app.last_input = now
        elif k == "activity":
            app.last_input = now
        elif k == "move":
            app.last_move = app.last_input = now
            mx, my = ev.pos
            over_head = math.hypot(*(a - b for a, b in zip(app.to_reel(mx, my), HEAD))) < 175
            if over_head and not app.drag:
                app.pet_until = now + 0.5
                app.spawn_heart(now)
        elif k == "button_down":
            app.click_t = app.last_input = now
        elif k == "password":
            app.password = ev.on
            app.last_pw_check = now
    app.taps = [t for t in app.taps if now - t[0] < TAP_KEEP][-TAP_MAX:]
    app.last_mouse = app.cursor


# ------------------------------------------------------------------ legacy (until app.py is rewired)
def poll(self, now):
    """The pre-Phase-3 poller, unchanged in behaviour. `self` is the DeskCat app."""
    li = win32.last_input_tick()
    if li != self.last_li or self.keys_down:                # something happened (or keys still held)
        self.last_li = li
        down = set(vk for vk in POLL_VKS if win32.user32.GetAsyncKeyState(vk) & 0x8000)
        new = down - self.keys_down
        released = self.keys_down - down
        for vk in new:
            self.taps.append((now, self.next_paw, KEY_LABEL.get(vk)))
            self.next_paw ^= 1
            self.last_key = self.last_input = now
        if (not new and not released and not down and self.cursor == self.last_mouse
                and not any(win32.user32.GetAsyncKeyState(v) & 0x8000 for v in (1, 2, 4))):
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
        state = bool(win32.user32.GetAsyncKeyState(vk) & 0x8000)
        if state and not self.buttons[b]:
            self.click_t = self.last_input = now
        self.buttons[b] = state

    if now - self.last_pw_check > 0.3:
        self.password = privacy.password_focused()
        self.last_pw_check = now
