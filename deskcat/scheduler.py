"""Renderer scheduling: wake/sleep, one frame, and the tick loop (fixed 60 fps deadlines).

Design (report 03 §4, PHASE2_DECISIONS.md decisions 5, 6 and 13)
- **One tick chain.** Ticks run on the Tk thread. Exactly one `root.after` id (`_after_id`) is pending
  at any time: every reschedule cancels the previous one first.
- **One wake path.** Background threads never call into the scheduler directly. That covers the frame
  timer and Raw Input. They call `Waker.wake()`, a coalesced `root.after(0, kick)`: at most one kick is
  queued at a time.
  - `kick()` acknowledges the wake, cancels the pending chain id and runs a tick.
  - Never call `wake()` from a ctypes WNDPROC on the Tk thread. Calling tkinter there kills the process.
- **Frame timer.** `start()` creates `frame_timer.FrameTimer(waker.wake)`.
  - Each tick arms it for the next wake time: the mid-frame input poll, the frame deadline, or the next
    animation edge while asleep.
  - A coarse fallback `after()` is still chained, so a dead timer degrades to late ticks, never to a
    frozen cat.
  - Without a frame timer (not started, creation failed, or it died), this is today's `after()`
    scheduling plus `timeBeginPeriod(1)` while awake ("legacy" mode). A non-high-resolution waitable
    timer also keeps the 1 ms period while awake.
- **Frame timing.** Deadlines are fixed: `next_frame += FRAME`. A frame is rendered for
  `max(now, next_frame)`. An early wake (legacy `after()` truncates to whole ms, up to 1.5 ms early) renders
  *for its deadline*, so the animation phase stays on the 1/60 s grid. A late wake (high-res timer: about
  0.4 ms) renders for `now`. That is never earlier than the time stamps `poll(now)` put on taps, clicks and
  hearts, so no animation age is ever negative.
  - **Lateness:** after a late frame, the next deadline skips ahead on the same grid to at least half a
    frame away. This prevents the old 1 ms double render.
- **Faults.** A throwing tick still advances `next_frame`. Its next wake is at least one frame away, and
  errors are printed throttled (type and message only, never key data). This fixes the old 1 kHz retry
  storm (report 03, P5).

Host interface. Everything is looked up on the app **at call time**, so the bench tools can patch it:
- **Required:** `app.root.after(ms, fn)` and `app.root.after_cancel(id)`; `app.poll(now)`;
  `app.animating(now) -> bool`; `app.draw_frame(t) -> bool` (True = something changed on screen); and the
  plain attributes `app.active`, `app.next_frame`, `app.static_frames`.
- **Optional:**
  - `app.tick` and `app.set_active`, the facade, used when present.
  - `app.cursor`: written with `win32.cursor_pos()` before `poll`.
  - `app.critter.update(now)`.
  - `app.last_topmost` with `app.hwnd` / `app.critter.hwnd`: topmost re-asserted every 2 s.
  - `app.next_change(now) -> float | None`: the next time the picture can start changing while asleep.
    Behaviour may provide it. The default is `timing.next_edge(now)`.

Module functions keep the facade used by app.py: `set_active(app, on)`, `draw_frame(app, now)` and
`tick(app)`. New: `start(app)`, `stop(app)` and `get(app).waker.wake` (handed to Input)."""
import math
import sys
import threading
import time
import traceback

from . import frame_timer, timing, win32

# Test seams (QA's tests/test_integration_smoke.py patches the first two; looked up at call time):
#   deskcat.scheduler.time        -> the clock (time.perf_counter)
#   deskcat.scheduler.cursor_pos  -> the cursor read before poll()
#   deskcat.scheduler.FrameTimer  -> None forces pure after() scheduling (legacy mode)
FrameTimer = frame_timer.FrameTimer


def cursor_pos():
    return win32.cursor_pos()


def _now():
    return time.perf_counter()

EARLY = 0.0015                 # a deadline this close counts as due (after() truncates whole ms)
FALLBACK_SLACK = 0.025         # awake: backup after() this long past the timer's wake time
ASLEEP_FALLBACK = 0.25         # asleep: backup after() this long past the timer's wake time
TOPMOST_EVERY = 2.0


class Waker:
    """Thread-safe, coalesced wake of the Tk thread: at most one `root.after(0, kick)` in flight."""

    def __init__(self, root_fn, kick):
        self._root_fn = root_fn                   # returns the Tk root (looked up at call time)
        self._kick = kick
        self._lock = threading.Lock()
        self._pending = False
        self.wakes = 0
        self.failures = 0

    @property
    def pending(self):
        return self._pending

    def wake(self):
        """Any thread (never a ctypes WNDPROC on the Tk thread). True if a kick was queued."""
        with self._lock:
            if self._pending:
                return False
            self._pending = True
        try:                                      # cross-thread: tkinter marshals to the Tk thread
            self._root_fn().after(0, self._kick)
        except Exception:                         # RuntimeError (no mainloop) / TclError (destroyed)
            with self._lock:
                self._pending = False             # one failure must not disable waking for good
            self.failures += 1
            return False
        self.wakes += 1
        return True

    def ack(self):
        """Tk thread: the queued kick ran, or a tick ran anyway; allow the next wake."""
        with self._lock:
            self._pending = False


class ErrorThrottle:
    """Print tick errors without flooding: the same error at most every 5 s, any error at most 1/s.
    Only the exception type and where it was raised are printed: never str(ex), which could carry a
    key label from input code (decision 13: no key data in logs)."""

    def __init__(self, clock, every=5.0, floor=1.0):
        self.clock, self.every, self.floor = clock, every, floor
        self._key, self._last, self.suppressed, self.total = None, -1e9, 0, 0

    def report(self, ex):
        now = self.clock()
        tb = traceback.extract_tb(ex.__traceback__)[-1:] if ex.__traceback__ else []
        where = f"{tb[0].filename.replace(chr(92), '/').rsplit('/', 1)[-1]}:{tb[0].lineno} in {tb[0].name}" if tb else "?"
        key = (type(ex).__name__, where)
        self.total += 1
        if now - self._last < (self.every if key == self._key else self.floor):
            self.suppressed += 1
            return False
        extra = f" (+{self.suppressed} suppressed)" if self.suppressed else ""
        print(f"frame error: {key[0]} at {key[1]}{extra}", file=sys.stderr)
        self._key, self._last, self.suppressed = key, now, 0
        return True


class Scheduler:
    def __init__(self, app, clock=_now):
        self.app = app
        self.clock = clock
        self.timer = None
        self.period_held = False
        self.stopped = False
        self.waker = Waker(lambda: self.app.root, self.kick)
        self.errors = ErrorThrottle(clock)
        self._after_id = None
        self.ticks = 0
        self.frames = 0

    # ------------------------------------------------------------------ lifecycle
    def start(self, timer_factory=None):
        """Create the frame timer (call from DeskCat.start(), once mainloop runs). False = legacy mode."""
        self.stopped = False
        if self.timer is None:
            factory = timer_factory or (FrameTimer.create if FrameTimer is not None else None)
            self.timer = factory(self.waker.wake) if factory is not None else None
            self._sync_period()
        return self.timer is not None

    def stop(self):
        """Stop the timer thread and the tick chain and release the 1 ms period. Call before root.destroy()."""
        self.stopped = True
        t, self.timer = self.timer, None
        if t is not None:
            t.stop(timeout=0.0)        # Tk thread: never join (the worker may be inside wake(), waiting for us);
        self._cancel()                 # the worker exits and closes its own handles right after
        self.set_active(False)
        self._sync_period()

    @property
    def mode(self):
        t = self.timer
        if t is None or not t.alive:
            return "legacy"
        return "highres" if t.high_res else "timer"

    # ------------------------------------------------------------------ renderer wake/sleep
    def set_active(self, on):
        app = self.app
        if on == app.active:
            return
        app.active = on
        self._sync_period()

    def _needs_period(self):
        t = self.timer
        return t is None or not t.alive or not t.high_res

    def _sync_period(self):
        """Hold timeBeginPeriod(1) exactly while awake without a high-resolution timer (always balanced)."""
        want = bool(self.app.active) and self._needs_period() and not self.stopped
        if want != self.period_held:
            (win32.winmm.timeBeginPeriod if want else win32.winmm.timeEndPeriod)(1)
            self.period_held = want

    # ------------------------------------------------------------------ the tick chain
    def kick(self):
        """Tk thread, queued by Waker.wake(): one immediate tick that replaces the pending chain."""
        self.waker.ack()
        if self.stopped:
            return
        self._cancel()
        self._run_tick()

    def _run_tick(self):
        fn = getattr(self.app, "tick", None)                  # facade (bench tools patch app.tick)
        (fn if callable(fn) else self.tick)()

    def _cancel(self):
        aid, self._after_id = self._after_id, None
        if aid is not None:
            try:
                self.app.root.after_cancel(aid)
            except Exception:
                pass

    def tick(self):
        if self.stopped:                                      # a kick or chain entry that outlived stop()
            return
        app = self.app
        now = self.clock()
        self.ticks += 1
        self.waker.ack()                                      # a tick ran: a stale pending flag must not block wakes
        failed = False
        try:
            if hasattr(app, "cursor"):
                app.cursor = cursor_pos()
            app.poll(now)
            critter = getattr(app, "critter", None)
            if critter is not None:
                critter.update(now)
            animating = app.animating(now)
            if animating and not app.active:
                self._set_active(True)
                app.next_frame = now
            if app.active and now >= app.next_frame - EARLY:
                target = max(now, app.next_frame)             # early wake: render for the deadline;
                #   late wake: render for now (never earlier than input stamped this tick: no negative ages)
                try:
                    changed = app.draw_frame(target)
                    app.static_frames = 0 if changed else app.static_frames + 1
                    self.frames += 1
                finally:
                    self._advance(now)                        # a throwing frame still moves on
                if not animating and app.static_frames >= 2:
                    self._set_active(False)                   # nothing moves: renderer sleeps
            self._topmost(app, now)
        except Exception as ex:                               # keep the pet alive on odd frames
            failed = True
            self.errors.report(ex)
            if app.active and app.next_frame <= now + EARLY:
                self._advance(now)
        if not self.stopped:
            self._reschedule(failed)

    def _set_active(self, on):
        fn = getattr(self.app, "set_active", None)
        (fn if callable(fn) else self.set_active)(on)

    def _advance(self, now):
        """next deadline on the fixed grid, at least half a frame after `now` (no catch-up bursts)."""
        F = timing.FRAME
        nxt = self.app.next_frame + F
        lim = now + F / 2
        if nxt < lim:
            nxt += math.ceil((lim - nxt) / F) * F
        self.app.next_frame = nxt

    def _topmost(self, app, now):
        last = getattr(app, "last_topmost", None)
        if last is None or now - last <= TOPMOST_EVERY:
            return
        app.last_topmost = now
        critter = getattr(app, "critter", None)
        win32.reassert_topmost([h for h in (getattr(app, "hwnd", None), getattr(critter, "hwnd", None)) if h])

    def _edge(self, now):
        fn = getattr(self.app, "next_change", None)
        edge = fn(now) if callable(fn) else timing.next_edge(now)
        return edge if edge is not None and edge > now else math.inf

    def _reschedule(self, failed):
        app = self.app
        now = self.clock()
        F = timing.FRAME
        t = self.timer
        if t is not None and not t.alive:                     # timer thread died: legacy from here on
            self.timer = None
            t.stop()
            self._sync_period()
            t = None
        if app.active:
            mid = app.next_frame - F / 2                      # one input poll midway (~120 Hz input)
            wake_at = mid if now < mid - 0.001 else app.next_frame
        else:
            poll = timing.IDLE_POLL if t is not None else timing.IDLE_POLL_MS / 1000
            wake_at = min(now + poll, self._edge(now))
        if failed:
            wake_at = max(wake_at, now + F)                   # never spin on a failing tick
        if t is not None and t.arm_at(wake_at):
            delay = wake_at - now + (FALLBACK_SLACK if app.active else ASLEEP_FALLBACK)
        else:
            delay = wake_at - now
        self._cancel()
        fn = getattr(app, "tick", None)                       # bench contract: root.after(ms, app.tick),
        self._after_id = app.root.after(max(1, int(delay * 1000)), fn if callable(fn) else self.tick)


# ---------------------------------------------------------------------- facade used by app.py
def get(app):
    """The app's Scheduler (created lazily, side-effect free: no thread until start())."""
    s = getattr(app, "_sched", None)
    if s is None:
        s = Scheduler(app)
        app._sched = s
    return s


def set_active(app, on):
    return get(app).set_active(on)


def tick(app):
    return get(app).tick()


def start(app):
    return get(app).start()


def stop(app):
    return get(app).stop()


def draw_frame(self, now):
    """Render one frame; returns False when nothing changed (identical frames are not pushed)."""
    S = self.state(now)
    sig = self.signature(S)
    changed = sig != self.last_sig
    if changed:
        self.win.show(self.render(S, now), self.x, self.y)
        self.last_sig = sig
    return self.critter.draw(now) or changed
