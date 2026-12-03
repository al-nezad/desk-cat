"""Scheduler test support (no tests here): the real deskcat.{timing,frame_timer,scheduler} modules, a fake
clock, a fake Tk root (after/after_cancel), a fake frame timer and an event-driven simulator. win32's
winmm / cursor_pos / reassert_topmost are swapped for recorders only between patch_win32() and
restore_win32() (setUpModule / tearDownModule of the scheduler tests). No Tk window, no input, no real
timers (the frame_timer tests in test_sched_timing_timer.py use a real waitable timer)."""
import types

from tests import helpers  # noqa: F401  (process isolation must run before any deskcat import)
import deskcat.frame_timer as frame_timer
import deskcat.scheduler as scheduler
import deskcat.timing as timing
import deskcat.win32 as win32


class FakeWinmm:
    def __init__(self):
        self.calls, self.depth = [], 0

    def timeBeginPeriod(self, n):
        self.calls.append("B")
        self.depth += 1
        return 0

    def timeEndPeriod(self, n):
        self.calls.append("E")
        self.depth -= 1
        return 0


_saved = {}


def patch_win32():
    for name, value in (("winmm", FakeWinmm()), ("cursor_pos", lambda: (0, 0)),
                        ("reassert_topmost", lambda hwnds: None)):
        _saved.setdefault(name, getattr(win32, name))
        setattr(win32, name, value)


def restore_win32():
    for name, value in _saved.items():
        setattr(win32, name, value)
    _saved.clear()


def load():
    return types.SimpleNamespace(scheduler=scheduler, timing=timing, frame_timer=frame_timer, win32=win32)


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeRoot:
    def __init__(self, clock):
        self.clock, self.q, self.seq, self.fail = clock, {}, 0, None

    def after(self, ms, fn):
        if self.fail:
            raise self.fail
        self.seq += 1
        aid = f"after#{self.seq}"
        self.q[aid] = (self.clock.t + ms / 1000, self.seq, fn)
        return aid

    def after_cancel(self, aid):
        self.q.pop(aid, None)


class FakeTimer:
    def __init__(self, wake, high_res=True):
        self.wake, self.high_res, self.alive, self.armed, self.arms = wake, high_res, True, None, []

    def arm_at(self, t):
        if not self.alive:
            return False
        self.armed = t
        self.arms.append(t)
        return True

    def stop(self, timeout=0.05):
        self.alive = False


class FakeApp:
    """Minimal host: the attributes and methods the scheduler looks up at call time."""

    def __init__(self, mod, clock, animating=lambda now: True, changed=lambda t: True, cost=lambda i: 0.0):
        self._mod, self.clock = mod, clock
        self.root = FakeRoot(clock)
        self.active, self.next_frame, self.static_frames = False, 0.0, 0
        self._anim, self._changed, self._cost = animating, changed, cost
        self.draws, self.polls = [], []          # draws: (wall time at start, target)

    def poll(self, now):
        self.polls.append(now)

    def animating(self, now):
        return self._anim(now)

    def draw_frame(self, t):
        self.draws.append((self.clock.t, t))
        self.clock.t += self._cost(len(self.draws) - 1)
        return self._changed(t)

    def set_active(self, on):
        return self._mod.set_active(self, on)

    def tick(self):
        return self._mod.tick(self)


def make(m, highres=True, timer=True, **kw):
    clock = Clock()
    app = FakeApp(m.scheduler, clock, **kw)
    s = m.scheduler.Scheduler(app, clock=clock)
    app._sched = s
    if timer:
        s.start(timer_factory=lambda wake: FakeTimer(wake, high_res=highres))
    return clock, app, s


def run(clock, app, s, until, timer_latency=0.0004, after_latency=0.0, on_event=None, max_rate=2000):
    """Discrete-event loop: timer expiries (armed + latency) call waker.wake(); after() entries fire at due.
    More than `max_rate` events per simulated second fails the test (a spinning scheduler)."""
    app.tick()
    budget = int((until - clock.t) * max_rate) + 50
    while True:
        budget -= 1
        if budget < 0:
            raise AssertionError("scheduler spins: event budget exhausted")
        t = s.timer if s.timer is not None and s.timer.alive and s.timer.armed is not None else None
        q = min(app.root.q.items(), key=lambda kv: (kv[1][0], kv[1][1])) if app.root.q else None
        t_due = t.armed + timer_latency if t else float("inf")
        q_due = q[1][0] + after_latency if q else float("inf")
        nxt = min(t_due, q_due)
        if nxt > until:
            break
        if t_due <= q_due:
            clock.t = max(clock.t, t_due)
            t.armed = None
            t.wake()
        else:
            del app.root.q[q[0]]
            clock.t = max(clock.t, q_due)
            q[1][2]()
        if on_event:
            on_event()
