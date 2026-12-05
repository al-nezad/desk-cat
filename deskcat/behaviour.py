"""Cat behaviour: input events -> cat state, the per-frame picture description, nap, petting, hearts,
pause/hide, and the "is anything animating" test. No Win32, no Tk.

Per PHASE2_DECISIONS 4 the state stays as plain attributes on the DeskCat app; every function takes the
app (`host`) first. Calls that v1.0.2 made through `self.` still go through the host at call time
(`host.to_reel`, `host.wag`, `host.spawn_heart`), so bench patches keep working.

Host attributes (v1.0.2 unless marked new):
  cfg (coat, desk, letters, nap_after), k, x, y, cursor, drag, critter, to_reel(), wag(), spawn_heart(),
  taps, next_paw, last_input, last_key, last_move, last_mouse, click_t, pet_until, happy_until,
  hearts, last_heart, sleep_start, password, last_pw_check,
  new: paused, hidden_until, input (contracts.InputSource, for resync), tuning (optional),
  beh (transition state, created on first use)

Events: contracts.InputEvent, consumed as the single source of truth (Input decides what is a key
press or a move):
  key_down    -> a tap (paw alternates; label "A".."Z"/"0".."9" or None). `guessed` is diagnostics only.
  activity    -> wakes (wheel, pen, button-up, ...); never taps
  move        -> last_move; at ev.pos over the head and not dragging: petting + heart
  button_down -> wakes; the mouse hops
  password    -> password (eyes slit, no keycaps)
While paused or hidden only "password" is applied. Like v1.0.2, events are stamped with the poll time `now`.

Tuning:
  LEGACY  v1.0.2 exactly (tests/test_behaviour_traces.py replays traces recorded from v1.0.2)
  TUNING  default, user-approved 2026-12-03: at most 4 keycaps fully visible as before, but the one pushed
          out by a 5th fades out within 0.1 s instead of vanishing (at most 5 drawn), and smooth
          transitions (head, look, tail, petting wiggle, nap bob and z's).
"""
import math
from dataclasses import dataclass

from .config import HIDE_MAX_AHEAD
from .geometry import HEAD
from .timing import CAT_BLINK, FRAME, TAIL_BURST, in_window

KEY_DOWN, ACTIVITY, BUTTON_DOWN, PASSWORD, MOVE = "key_down", "activity", "button_down", "password", "move"

HEAD_R = 175                   # petting radius around HEAD, reel units
PET_HOVER, PET_CLICK = 0.5, 1.2
HEART_GAP, HEART_LIFE = 0.45, 1.0
TAP_LIFE, LIFT_T, POP_LIFE = 0.8, 0.2, 0.75
LOOK_KEYS = (600, 1360)        # where the eyes go while typing
NAP_MIN, NAP_MAX, NAP_DEFAULT = 15, 300, 45


@dataclass(frozen=True)
class Tuning:
    tap_cap: int               # taps kept (also bounded by TAP_LIFE)
    pop_cap: int               # keycaps fully shown
    pop_fade: float | None     # None: older keycaps are cut (v1.0.2); else the newest pushed-out one fades
    smooth: bool               # transition followers on/off
    head_tau: float = 0.08     # critically damped follower time constant (1/omega), s
    look_tau: float = 0.08
    tail_tau: float = 0.15     # tail amplitude follower, critically damped (about 0.7 s to 95 %)
    pet_ramp: float = 0.15     # petting wiggle amplitude ramp, s
    bob_ramp: float = 0.3      # nap head-bob amplitude ramp, s


LEGACY = Tuning(tap_cap=6, pop_cap=4, pop_fade=None, smooth=False)
# tap_cap 16 only keeps the pushed-out keycap's tap alive while it fades (paw lifts use taps < 0.2 s old).
TUNING = Tuning(tap_cap=16, pop_cap=4, pop_fade=0.1, smooth=True)


def tuning(host):
    return getattr(host, "tuning", None) or TUNING


# ------------------------------------------------------------------ setup
def init_fields(host, now, cursor, wall=None):
    """The behaviour fields of DeskCat.__init__ plus the new ones. `wall` = time.time(): a persisted timed
    hide (cfg["hidden_until"], epoch s) still in the future is restored; a past or invalid one is dropped."""
    host.taps = []                 # (time, paw, label)
    host.next_paw = 1
    host.last_input = now
    host.last_key = -9.0
    host.last_move = -9.0
    host.last_mouse = cursor
    host.click_t = -9.0
    host.pet_until = -9.0
    host.happy_until = -9.0
    host.hearts = []
    host.last_heart = -9.0
    host.sleep_start = None
    host.password = False
    host.last_pw_check = 0.0
    host.paused = host.cfg.get("paused") is True
    hu = host.cfg.get("hidden_until")
    ok = wall is not None and isinstance(hu, (int, float)) and not isinstance(hu, bool) and math.isfinite(hu)
    host.hidden_until = float(hu) if ok and hu > wall else None
    host.beh = _Tween()


def clamp_nap_after(v):
    """Settings value -> int seconds in 15..300 (non-numbers -> 45)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return NAP_DEFAULT
    return int(max(NAP_MIN, min(NAP_MAX, round(v))))


# ------------------------------------------------------------------ input
def spawn_heart(host, now):
    if now - host.last_heart > HEART_GAP:
        host.hearts.append((now, 480 + 220 * (len(host.hearts) % 2)))
        host.last_heart = now


def apply_event(host, ev, now):
    kind = ev.kind
    if kind == PASSWORD:
        host.password = ev.on
        host.last_pw_check = now
        return
    if getattr(host, "paused", False) or getattr(host, "hidden_until", None) is not None:
        return                                        # paused or hidden: no reactions to global input
    if kind == KEY_DOWN:
        host.taps.append((now, host.next_paw, ev.label))
        host.next_paw ^= 1
        host.last_key = host.last_input = now
    elif kind == ACTIVITY:
        host.last_input = now
    elif kind == MOVE:
        host.last_move = host.last_input = now
        mx, my = ev.pos
        over_head = math.hypot(*(a - b for a, b in zip(host.to_reel(mx, my), HEAD))) < HEAD_R
        if over_head and not host.drag:
            host.pet_until = now + PET_HOVER
            host.spawn_heart(now)
    elif kind == BUTTON_DOWN:
        host.click_t = host.last_input = now


def step(host, now, events, cursor):
    """Apply one drain of InputEvents (replaces input_poll.apply_events_legacy). `cursor` is the position
    the app read this tick; it is used for look/petting/critter targeting, never to detect moves."""
    for ev in events:
        apply_event(host, ev, now)
    host.taps = [t for t in host.taps if now - t[0] < TAP_LIFE][-tuning(host).tap_cap:]
    host.last_mouse = cursor


AI_TAP_GAPS = (0.10, 0.14, 0.09, 0.17, 0.11, 0.13, 0.22, 0.10)   # s between paw taps: a natural, uneven rhythm


def ai_typing(host, now):
    """While the connected AI writes its answer, the cat types along: paw taps only, no letters. Nothing while
    paused or hidden. Called by the app's poll() each tick while the chat is waiting; True if it typed."""
    if getattr(host, "paused", False) or getattr(host, "hidden_until", None) is not None:
        return False
    n = getattr(host, "ai_tap_n", 0)
    last = host.taps[-1][0] if host.taps else -9.0
    if now - last < AI_TAP_GAPS[n % len(AI_TAP_GAPS)]:
        return False
    host.ai_tap_n = n + 1
    host.taps.append((now, host.next_paw, None))
    host.next_paw ^= 1
    host.last_key = host.last_input = now
    return True


def cat_clicked(host, now):
    """A plain left click on the cat (on_release without a drag). Works while paused, and then also
    wakes the cat (the global button edge is not applied while paused)."""
    host.happy_until = now + PET_CLICK
    host.spawn_heart(now)
    if getattr(host, "paused", False):
        host.last_input = now


# ------------------------------------------------------------------ pause / hide
def resync(host, now, cursor):
    """resync_input() on resume/unhide: the input source forgets held keys and old clicks, and the
    behaviour forgets moves, taps and the hop; the nap clock restarts (the cat is awake)."""
    src = getattr(host, "input", None)
    if src is not None:
        src.resync(now, cursor)
    host.last_mouse = tuple(cursor)
    host.last_move = -9.0
    host.click_t = -9.0
    host.taps = []
    host.last_input = now
    host.critter.last_t = now


def set_paused(host, on, now, cursor):
    """Pause reactions (persisted by the app via persisted()). Paused: no taps, keycaps, chase, hop or
    hover petting; the cat still naps; drag, menu and click-to-pet still work."""
    on = bool(on)
    if on == bool(getattr(host, "paused", False)):
        return
    host.paused = on
    if on:
        host.taps = []                                # no letters linger on a shared screen
        host.last_move = -9.0                         # the mouse goes home
        host.pet_until = -9.0
        host.click_t = -9.0
    else:
        resync(host, now, cursor)


def hide_for(host, seconds, wall):
    """seconds=None: until shown (not persisted). Else a wall-clock deadline (persisted by the app)."""
    host.hidden_until = math.inf if seconds is None else wall + float(seconds)
    host.taps, host.hearts = [], []
    host.pet_until = host.happy_until = -9.0
    host.drag = None


def _deadline(host, wall):
    """hidden_until, or `wall` (= expired) when a timed deadline lies more than HIDE_MAX_AHEAD ahead: the
    wall clock went back after hide_for (manual change, bad NTP step). Same guard as config on load."""
    hu = getattr(host, "hidden_until", None)
    if hu is not None and math.isfinite(hu) and hu - wall > HIDE_MAX_AHEAD:
        return wall
    return hu


def is_hidden(host, wall):
    hu = _deadline(host, wall)
    return hu is not None and wall < hu


def hide_expired(host, wall):
    """True once a timed hide has run out, or its deadline became implausible (the app then calls unhide)."""
    hu = _deadline(host, wall)
    return hu is not None and wall >= hu


def unhide(host, now, cursor):
    host.hidden_until = None
    resync(host, now, cursor)
    host.critter.snap_home(now)
    host.beh = _Tween()


def persisted(host):
    """Settings keys the app writes: paused always, hidden_until only when finite."""
    hu = getattr(host, "hidden_until", None)
    return dict(paused=bool(getattr(host, "paused", False)),
                hidden_until=hu if hu is not None and math.isfinite(hu) else None)


# ------------------------------------------------------------------ transitions
class _Tween:
    """Follower state for smooth transitions (Tuning.smooth)."""

    def __init__(self):
        self.t = None                      # last frame time
        self.head = None                   # [x, y, vx, vy] of the head base offset
        self.look = None                   # [x, y, vx, vy] of the look point (reel)
        self.tail = None                   # [amplitude, 0, velocity, 0]
        self.tail_t = None
        self.pet = 0.0                     # wiggle envelope 0..1
        self.pet_t0 = 0.0                  # wiggle phase anchor
        self.bob = 0.0                     # nap bob envelope 0..1
        self.sleep_ts = 0.0                # nap clock (keeps running while the bob fades out)
        self.asleep = False                # sleeping at the last frame
        self.wake_t = None                 # z drift-out after waking
        self.wake_ts = 0.0
        self.evicted = {}                  # (tap time, paw) -> (pushed-out time, age then, fade s) of the fading cap
        self.busy = False                  # a transition is still moving (keeps the renderer awake)


def _beh(host):
    tw = getattr(host, "beh", None)
    if tw is None:
        tw = host.beh = _Tween()
    return tw


def _frame_dt(last, now):
    """Follower step. A gap longer than 0.1 s means the renderer slept (followers were settled): step one
    frame, so the first frame after a wake-up moves no more than any other frame."""
    if last is None:
        return 0.0
    gap = now - last
    return FRAME if gap > 0.1 else min(0.05, max(0.0, gap))


def _follow(st, target, omega, dt):
    """Critically damped follower, exact step of x'' = -2w x' - w^2 (x - g); stable for any dt."""
    e = math.exp(-omega * dt)
    for i in (0, 1):
        d = st[i] - target[i]
        tmp = (st[i + 2] + omega * d) * dt
        st[i] = target[i] + (d + tmp) * e
        st[i + 2] = (st[i + 2] - omega * tmp) * e


def _ramp(v, up, dt, ramp):
    return min(1.0, v + dt / ramp) if up else max(0.0, v - dt / ramp)


def _cap_pops(host, now, pops, T):
    """Keycaps: the newest pop_cap as they are. v1.0.2 cut the rest. With pop_fade, the newest pushed-out
    keycap keeps rising but ages faster from the moment it was pushed out, so it reaches the end of its
    fade (age 0.75, alpha 0) without a jump in position. Any older one is dropped, so at most pop_cap + 1
    are drawn. The fade lasts pop_fade s, or less when keys come faster: one frame less than the gap
    between the two newest keycaps, so at a steady rhythm each fade has ended before the next push-out."""
    keep = [p[:3] for p in pops[-T.pop_cap:]]
    if T.pop_fade is None:
        return keep
    tw = _beh(host)
    if len(pops) <= T.pop_cap:
        tw.evicted.clear()
        return keep
    age, label, paw, t0 = pops[-T.pop_cap - 1]
    key = (t0, paw)                                   # taps of one poll share t0 but alternate paws
    if key not in tw.evicted:
        gap = pops[-1][3] - pops[-2][3]               # typing rhythm
        tw.evicted.clear()                            # a newer one was pushed out: older fading caps go
        tw.evicted[key] = (now, age, min(T.pop_fade, max(FRAME, gap - FRAME)))
    te, ae, fade = tw.evicted[key]
    fast = ae + (now - te) * (POP_LIFE - ae) / fade
    return [(fast, label, paw)] + keep if fast < POP_LIFE else keep


def _head_from_look(look):
    return (max(-12, min(12, (look[0] - 570) * 0.03)), max(-6, min(8, (look[1] - 900) * 0.015)))


def _zs(ts, i_ok=None):
    return [((((ts + i * 0.45) % 1.35) / 1.3), i) for i in range(3)
            if ((ts + i * 0.45) % 1.35) < 1.3 and (i_ok is None or i_ok(i))]


def _z_started(ts):
    """Staggered entry: z i first appears when its cycle wraps, so each starts at the bottom."""
    return lambda i: i == 0 or ts >= 1.35 - i * 0.45


# ------------------------------------------------------------------ frame state
def state(host, now):
    """DeskCat.state(now): the per-frame picture description (contracts.FrameState)."""
    T = tuning(host)
    idle = now - host.last_input
    sleeping = idle > host.cfg["nap_after"]
    if sleeping and host.sleep_start is None:
        host.sleep_start = now
    slept_since = host.sleep_start
    if not sleeping:
        host.sleep_start = None
    petting = now < host.pet_until or now < host.happy_until

    m = host.critter
    if m.speed > 25 or now - host.last_move < 1.4 or now - host.last_key > 1.0:
        look = host.to_reel(*m.center())                           # watch the mouse
    else:
        look = LOOK_KEYS                                           # typing: eyes on the keys

    lp = rp = 0.0
    pops = []
    for t0, paw, label in host.taps:
        age = now - t0
        if age < LIFT_T:
            lift = math.sin(math.pi * age / LIFT_T)
            if paw == 0:
                lp = max(lp, lift)
            else:
                rp = max(rp, lift)
        if label and host.cfg["letters"] and not host.password and age < POP_LIFE:
            pops.append((age, label, paw, t0))
    pops = _cap_pops(host, now, pops, T)

    if T.smooth:
        head, look, zs = _smooth_head(host, now, T, sleeping, petting, look, slept_since)
    else:
        head = _head_from_look(look)
        zs = []
        if sleeping:
            ts = now - host.sleep_start
            head = (0, 18 + 5 * math.sin(ts * 2.6))
            zs = _zs(ts)
        elif petting:
            wig = math.sin(now * 7)
            head = (6 * wig, 6 + 4 * abs(wig))

    eyes = "open"
    if sleeping:
        eyes = "closed"
        look = None
    elif petting:
        eyes = "happy"
    elif host.password:
        eyes = "slit"
    elif in_window(now, CAT_BLINK):
        eyes = "blink"

    host.hearts = [h for h in host.hearts if now - h[0] < HEART_LIFE]
    hearts = [((now - t0) / HEART_LIFE, hx) for t0, hx in host.hearts]
    click = (now - host.click_t) / 0.35 if now - host.click_t < 0.35 else None
    return dict(coat=host.cfg["coat"], desk=host.cfg["desk"], head=head, look=look, eyes=eyes, lp=lp, rp=rp,
                pops=pops, zs=zs, hearts=hearts, click=click, wag=host.wag(now, idle))


frame_state = state


def _smooth_head(host, now, T, sleeping, petting, look, slept_since):
    tw = _beh(host)
    dt = _frame_dt(tw.t, now)
    tw.t = now
    # look point, followed in reel space (removes the typing <-> mouse switch jump); frozen while asleep
    if tw.look is None:
        tw.look = [look[0], look[1], 0.0, 0.0]
    elif not sleeping:
        _follow(tw.look, look, 1 / T.look_tau, dt)
    look_s = (tw.look[0], tw.look[1])
    # envelopes and anchors
    if petting and tw.pet == 0.0:
        tw.pet_t0 = now                                            # wiggle starts at phase 0
    tw.pet = _ramp(tw.pet, petting and not sleeping, dt, T.pet_ramp)
    if sleeping:
        tw.sleep_ts = now - slept_since
        tw.wake_t, tw.asleep = None, True
    else:
        if tw.asleep:                                              # first awake frame
            tw.asleep = False
            tw.wake_t, tw.wake_ts = now, tw.sleep_ts               # z's drift out, none respawns
        if tw.bob > 0.0:
            tw.sleep_ts += dt                                      # the bob keeps its phase while it fades
    tw.bob = _ramp(tw.bob, sleeping, dt, T.bob_ramp)
    # base head offset, followed; wiggle and bob ride on top with their envelopes
    if sleeping:
        base = (0.0, 18.0)
    elif petting:
        base = (0.0, 6.0)
    else:
        base = _head_from_look(look_s)
    if tw.head is None:
        tw.head = [base[0], base[1], 0.0, 0.0]
    else:
        _follow(tw.head, base, 1 / T.head_tau, dt)
    wig = math.sin((now - tw.pet_t0) * 7)
    bob = 5 * math.sin(tw.sleep_ts * 2.6)
    head = (tw.head[0] + tw.pet * 6 * wig, tw.head[1] + tw.pet * 4 * abs(wig) + tw.bob * bob)
    # z's: staggered entry; after waking the visible ones float on and none respawns
    if sleeping:
        zs = _zs(tw.sleep_ts, _z_started(tw.sleep_ts))
    elif tw.wake_t is not None and now - tw.wake_t < 1.35:
        w0 = tw.wake_ts
        ts = w0 + (now - tw.wake_t)
        alive = {i for _, i in _zs(w0, _z_started(w0))}
        zs = [(age, i) for age, i in _zs(ts) if i in alive and (w0 + i * 0.45) % 1.35 <= (ts + i * 0.45) % 1.35]
    else:
        zs = []
        tw.wake_t = None
    hd = abs(tw.head[0] - base[0]) + abs(tw.head[1] - base[1]) > 0.02 or abs(tw.head[2]) + abs(tw.head[3]) > 0.05
    lk = not sleeping and (abs(look_s[0] - look[0]) + abs(look_s[1] - look[1]) > 0.5
                           or abs(tw.look[2]) + abs(tw.look[3]) > 1.0)
    tw.busy = bool(hd or lk or 0.0 < tw.pet < 1.0 or 0.0 < tw.bob < 1.0 or (zs and not sleeping))
    return head, look_s, zs


def wag(host, now, idle):
    """Tail sway; smoothed, the amplitude follows its target (no pop at 6 s idle or on the first input)."""
    if idle < 6:
        amp = 1.0
    else:
        period, duration = TAIL_BURST
        ph = now % period
        amp = math.sin(math.pi * ph / duration) if ph < duration else 0.0
    T = tuning(host)
    if T.smooth:
        tw = _beh(host)
        if tw.tail is None:
            tw.tail = [amp, 0.0, 0.0, 0.0]
        else:
            _follow(tw.tail, (amp, 0.0), 1 / T.tail_tau, _frame_dt(tw.tail_t, now))
            if abs(tw.tail[0] - amp) > 0.002 or abs(tw.tail[2]) > 0.01:
                tw.busy = True
        tw.tail_t = now
        amp = tw.tail[0]
    return round(14 * amp * math.sin(now * 2.4), 1)


# ------------------------------------------------------------------ scheduling
def animating(host, now, wall=None):
    """True while anything on screen can change. Never while hidden (`wall` = time.time(); without it
    any hidden_until counts as hidden)."""
    if wall is None:
        if getattr(host, "hidden_until", None) is not None:
            return False
    elif is_hidden(host, wall):
        return False
    idle = now - host.last_input
    beh = getattr(host, "beh", None)
    return bool(
        host.drag or host.taps or host.hearts
        or host.critter.animating(now)
        or now < host.pet_until or now < host.happy_until
        or idle > host.cfg["nap_after"]
        or idle < 6 or in_window(now, TAIL_BURST)
        or in_window(now, CAT_BLINK)
        or (beh is not None and beh.busy))
