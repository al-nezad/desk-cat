"""High-resolution frame timer: a waitable-timer thread that calls `wake()` at armed deadlines.

    t = FrameTimer.create(wake)       # FrameTimer, or None when no waitable timer can be created
    t.arm_at(deadline)                # deadline in time.perf_counter() seconds; re-arming replaces it
    t.stop()                          # idempotent; never blocks more than ~0.05 s

Measured (Phase 1, report 03), without timeBeginPeriod in the process:
- The HIGH_RESOLUTION timer is late by a median of 0.40 ms (p95 0.72 ms).
- A normal waitable timer is late by a median of 7.9 ms (15.6 ms tick).
The timer therefore replaces timeBeginPeriod(1). The scheduler keeps holding the 1 ms period only when
`high_res` is False.

Threading rules (PHASE2_DECISIONS.md, decision 5):
- The worker thread only waits on kernel handles and calls `wake`.
- `wake` must be thread-safe. In Desk Cat it is `scheduler.Waker.wake`, a coalesced cross-thread
  `root.after(0, kick)`.
- Nothing here touches tkinter.

`arm_at` is called from the Tk thread. `SetWaitableTimer` may be re-armed while the worker waits on the
handle: the new due time replaces the old one.

Kernel32 entry points are private WINFUNCTYPE prototypes (`frame_timer._k32`). No argtypes/restype are
assigned on a shared DLL object, so win32.py stays the one owner of process-global declarations. Tests
patch `frame_timer._k32`."""
import ctypes
import ctypes.wintypes as wt
import threading
import time
import types

CREATE_WAITABLE_TIMER_HIGH_RESOLUTION = 0x00000002    # Windows 10 1803+
TIMER_ALL_ACCESS = 0x001F0003
WAIT_OBJECT_0, WAIT_FAILED, INFINITE = 0x0, 0xFFFFFFFF, 0xFFFFFFFF


def _load_kernel32():
    """Private, prototyped kernel32 entry points (ctypes.WINFUNCTYPE). No process-global argtypes/restype
    are assigned, so win32.py stays the single owner of shared declarations (importgraph hygiene)."""
    try:
        dll = ctypes.WinDLL("kernel32", use_last_error=True)
    except (AttributeError, OSError):                 # not Windows: no frame timer
        return None

    def fn(name, restype, *argtypes):
        return ctypes.WINFUNCTYPE(restype, *argtypes, use_last_error=True)((name, dll))
    H, P = wt.HANDLE, ctypes.c_void_p
    return types.SimpleNamespace(
        CreateWaitableTimerExW=fn("CreateWaitableTimerExW", H, P, wt.LPCWSTR, wt.DWORD, wt.DWORD),
        SetWaitableTimer=fn("SetWaitableTimer", wt.BOOL, H, ctypes.POINTER(ctypes.c_longlong), wt.LONG, P, P, wt.BOOL),
        CancelWaitableTimer=fn("CancelWaitableTimer", wt.BOOL, H),
        CreateEventW=fn("CreateEventW", H, P, wt.BOOL, wt.BOOL, wt.LPCWSTR),
        SetEvent=fn("SetEvent", wt.BOOL, H),
        CloseHandle=fn("CloseHandle", wt.BOOL, H),
        WaitForMultipleObjects=fn("WaitForMultipleObjects", wt.DWORD, wt.DWORD, ctypes.POINTER(H), wt.BOOL, wt.DWORD),
    )


_k32 = _load_kernel32()


class FrameTimer:
    """One worker thread waits on [stop event, waitable timer]; each timer expiry calls `wake()`."""

    def __init__(self, wake, name="DeskCat-frame-timer"):
        k = _k32
        if k is None:
            raise OSError("no kernel32")
        self.wake = wake
        self.high_res = True
        self._timer = k.CreateWaitableTimerExW(None, None, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS)
        if not self._timer:                           # pre-1803 Windows: ERROR_INVALID_PARAMETER
            self.high_res = False
            self._timer = k.CreateWaitableTimerExW(None, None, 0, TIMER_ALL_ACCESS)
        if not self._timer:
            raise OSError(ctypes.get_last_error(), "CreateWaitableTimerExW failed")
        self._stop_ev = k.CreateEventW(None, True, False, None)          # manual reset
        if not self._stop_ev:
            k.CloseHandle(self._timer)
            raise OSError(ctypes.get_last_error(), "CreateEventW failed")
        self._handles = (wt.HANDLE * 2)(self._stop_ev, self._timer)
        self._lock = threading.Lock()                 # guards the handles: the worker thread closes them
        self._closed = False
        self._stopping = False
        self.alive = True
        self.fired = 0                                # expiries delivered to wake()
        self.wake_errors = 0
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    @classmethod
    def create(cls, wake, **kw):
        """FrameTimer with the best available timer, or None (caller falls back to after() scheduling)."""
        try:
            return cls(wake, **kw)
        except OSError:
            return None

    def arm_at(self, deadline):
        """Fire once at `deadline` (perf_counter seconds), replacing any earlier arming. True if armed."""
        ticks = int((deadline - time.perf_counter()) * 1e7)          # 100 ns units
        due = ctypes.c_longlong(-max(1, ticks))                      # negative = relative
        with self._lock:
            if not self.alive or self._stopping or self._closed:
                return False
            if not _k32.SetWaitableTimer(self._timer, ctypes.byref(due), 0, None, None, False):
                self.alive = False
                return False
        return True

    def _run(self):
        k = _k32
        try:
            while True:
                r = k.WaitForMultipleObjects(2, self._handles, False, INFINITE)
                if r == WAIT_OBJECT_0 or self._stopping:
                    break
                if r != WAIT_OBJECT_0 + 1:                            # WAIT_FAILED / abandoned
                    break
                self.fired += 1
                try:
                    self.wake()
                except Exception:                                     # never let the thread die on a wake
                    self.wake_errors += 1
        finally:
            self.alive = False
            with self._lock:                                          # the worker owns the handles:
                if not self._closed:                                  # closed exactly once, never under a waiter
                    self._closed = True
                    k.CancelWaitableTimer(self._timer)
                    k.CloseHandle(self._timer)
                    k.CloseHandle(self._stop_ev)

    def stop(self, timeout=0.05):
        """Signal the worker and wait briefly. If the worker is inside wake() (a cross-thread root.after
        that waits for the Tk thread, e.g. when stop() itself runs on the Tk thread), do not block:
        the worker exits and closes its handles as soon as that call returns."""
        with self._lock:
            if self._stopping:
                return
            self._stopping = True
            if not self._closed:
                _k32.SetEvent(self._stop_ev)
                _k32.CancelWaitableTimer(self._timer)
        self.alive = False
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout)
