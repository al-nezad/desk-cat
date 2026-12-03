"""Raw Input keyboard backend (owner: Input & Privacy).

Design (Phase 2 decision 7, report 02 section 4):
- Keyboard only. A dedicated daemon thread owns a message-only window, registers it with
  RegisterRawInputDevices(usage page 1, usage 6, RIDEV_INPUTSINK) and runs its own GetMessageW loop.
  Nothing here runs on the Tk thread except `drain()`, `start()`, `resync()` and `stop()`.
- The window procedure never touches tkinter (a tkinter call from a ctypes WNDPROC aborts the
  process; reproduced in Phase 1). It parses the record, suppresses auto-repeat, applies the privacy
  filter, appends an InputEvent to a bounded deque and calls the `wake` callable (the scheduler's
  coalesced Waker.wake). `wake` is called on the input thread and must be thread-safe.
- Mouse, wheel, buttons, activity and the periodic password check stay polled once per tick
  (`input_poll.PointerPoller`), as decided.
- Fallback: `start()` returns False if the thread, window or registration fails (`failure` says why).
  If the thread dies later, `drain()` switches itself to polling (`active_backend == "poll"`).
  `start_input_source()` wraps both rules for the app.
- Privacy: only whitelisted labels (A-Z, 0-9), redacted at key time when letters are off or a
  password edit has focus; the queue holds at most QUEUE_MAX events and drain drops key events
  older than MAX_AGE; the key tracker holds only scan codes of keys currently held.
- Threads: the input thread owns the tracker and `_thread_pw` and only appends to the deque. The
  Tk thread owns `pointer` (incl. the reported password state): queued password events are applied
  in `drain()` and never dropped by age; a lost one is re-reported by the periodic check.
"""
import collections
import ctypes
import ctypes.wintypes as wt
import itertools
import os
import threading
import time

from . import input_poll, privacy
from .contracts import InputEvent

# ------------------------------------------------------------------ Raw Input structs (x64: 16/24/16/24/48)
class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wt.USHORT), ("usUsage", wt.USHORT), ("dwFlags", wt.DWORD), ("hwndTarget", wt.HWND)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", wt.DWORD), ("dwSize", wt.DWORD), ("hDevice", wt.HANDLE), ("wParam", wt.WPARAM)]


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [("MakeCode", wt.USHORT), ("Flags", wt.USHORT), ("Reserved", wt.USHORT), ("VKey", wt.USHORT),
                ("Message", wt.UINT), ("ExtraInformation", wt.ULONG)]


class _RAWMOUSEBUTTONS(ctypes.Structure):
    _fields_ = [("usButtonFlags", wt.USHORT), ("usButtonData", wt.USHORT)]


class _RAWMOUSEBUTTONSUNION(ctypes.Union):
    _anonymous_ = ("s",)
    _fields_ = [("ulButtons", wt.ULONG), ("s", _RAWMOUSEBUTTONS)]


class RAWMOUSE(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("usFlags", wt.USHORT), ("u", _RAWMOUSEBUTTONSUNION), ("ulRawButtons", wt.ULONG),
                ("lLastX", wt.LONG), ("lLastY", wt.LONG), ("ulExtraInformation", wt.ULONG)]


class RAWHID(ctypes.Structure):
    _fields_ = [("dwSizeHid", wt.DWORD), ("dwCount", wt.DWORD), ("bRawData", wt.BYTE * 1)]


class _RAWDATA(ctypes.Union):
    _fields_ = [("mouse", RAWMOUSE), ("keyboard", RAWKEYBOARD), ("hid", RAWHID)]


class RAWINPUT(ctypes.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("data", _RAWDATA)]


_PTR64 = ctypes.sizeof(ctypes.c_void_p) == 8
assert ctypes.sizeof(RAWINPUTHEADER) == (24 if _PTR64 else 16)
assert ctypes.sizeof(RAWINPUT) == (48 if _PTR64 else 40)

# ------------------------------------------------------------------ private Win32 declarations
# Lead decision (Phase 3): input_raw keeps its OWN WinDLL instances so these argtypes never touch the
# shared ctypes.windll objects that win32.py and the bench tools use. To be consolidated into win32.py
# later (Platform): WNDPROC, WNDCLASSEXW, HWND_MESSAGE and the function declarations below.
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_VP = ctypes.c_void_p
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
HWND_MESSAGE = wt.HWND(-3)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON)]


def _decl(fn, argtypes, restype):
    fn.argtypes, fn.restype = argtypes, restype


_decl(_kernel32.GetModuleHandleW, [wt.LPCWSTR], wt.HMODULE)
_decl(_kernel32.GetCurrentThreadId, [], wt.DWORD)
_decl(_user32.DefWindowProcW, [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM], LRESULT)
_decl(_user32.RegisterClassExW, [_VP], wt.ATOM)
_decl(_user32.UnregisterClassW, [wt.LPCWSTR, wt.HINSTANCE], wt.BOOL)
_decl(_user32.CreateWindowExW, [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID], wt.HWND)
_decl(_user32.DestroyWindow, [wt.HWND], wt.BOOL)
_decl(_user32.GetMessageW, [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT], wt.BOOL)
_decl(_user32.DispatchMessageW, [ctypes.POINTER(wt.MSG)], LRESULT)
_decl(_user32.PostMessageW, [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM], wt.BOOL)
_decl(_user32.PostThreadMessageW, [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM], wt.BOOL)
_decl(_user32.SetTimer, [wt.HWND, ctypes.c_size_t, wt.UINT, _VP], ctypes.c_size_t)
_decl(_user32.KillTimer, [wt.HWND, ctypes.c_size_t], wt.BOOL)
_decl(_user32.RegisterRawInputDevices, [_VP, wt.UINT, wt.UINT], wt.BOOL)
_decl(_user32.GetRegisteredRawInputDevices, [_VP, ctypes.POINTER(wt.UINT), wt.UINT], wt.UINT)
_decl(_user32.GetRawInputData, [wt.HANDLE, wt.UINT, _VP, ctypes.POINTER(wt.UINT), wt.UINT], wt.UINT)


def post_message(hwnd, msg, wparam, lparam):
    """PostMessageW with 64-bit-safe declarations (used by the loopback tests)."""
    return _user32.PostMessageW(hwnd, msg, wparam, lparam)

WM_TIMER, WM_INPUT, WM_QUIT, WM_APP = 0x0113, 0x00FF, 0x0012, 0x8000
WM_TEST_INPUT = WM_APP + 0x101               # only handled when a test reader is installed
RID_INPUT, RIM_TYPEKEYBOARD = 0x10000003, 1
RIDEV_REMOVE, RIDEV_INPUTSINK = 0x00000001, 0x00000100
RI_KEY_BREAK, RI_KEY_E0, RI_KEY_E1 = 1, 2, 4
VK_PACKET, VK_NONE = 0xE7, 0xFF
FAKE_SHIFT_MAKES = (0x2A, 0x36)              # with E0: synthetic shifts around numpad nav keys / PrintScreen
SWEEP_TIMER_ID, SWEEP_MS = 1, 500
STALE_AFTER = 1.2                            # s without make/repeat before a "down" key is re-checked
QUEUE_MAX = 32
MAX_AGE = 0.8                                # s; older events are dropped at drain
START_TIMEOUT = 1.0
STOP_JOIN = 0.2
_U64 = 0xFFFFFFFFFFFFFFFF
_class_ids = itertools.count(1)


def parse_rawinput(buf):
    """(make, flags, vkey) for a keyboard RAWINPUT record given as bytes, else None."""
    if len(buf) < ctypes.sizeof(RAWINPUTHEADER) + ctypes.sizeof(RAWKEYBOARD):
        return None
    ri = RAWINPUT.from_buffer_copy(bytes(buf).ljust(ctypes.sizeof(RAWINPUT), b"\0"))
    return _keyboard_fields(ri)


def _keyboard_fields(ri):
    if ri.header.dwType != RIM_TYPEKEYBOARD:
        return None
    kb = ri.data.keyboard
    return kb.MakeCode, kb.Flags, kb.VKey


class KeyTracker:
    """Make/break to key-down edges. Pure logic; owned by the input thread only."""

    def __init__(self):
        self.down = {}                       # key id -> [vk, time of last make]

    @staticmethod
    def key_id(make, flags, vkey):
        if vkey == VK_PACKET or make == 0:
            return 0x10000 | vkey             # VK_PACKET's MakeCode is a Unicode character: never keep it
        return make | (0x100 if flags & RI_KEY_E0 else 0) | (0x200 if flags & RI_KEY_E1 else 0)

    def feed(self, make, flags, vkey, t):
        """True when this record is a new key press (a paw tap)."""
        if vkey == VK_NONE or (vkey == 0 and make == 0):
            return False                      # fake keys of E0/E1 sequences, empty records
        if flags & RI_KEY_E0 and make in FAKE_SHIFT_MAKES:
            return False
        kid = self.key_id(make, flags, vkey)
        if flags & RI_KEY_BREAK:
            self.down.pop(kid, None)
            return False
        entry = self.down.get(kid)
        if entry is not None:                 # auto-repeat
            entry[1] = t
            return False
        self.down[kid] = [vkey, t]
        return True

    def sweep(self, t, is_down):
        """Forget keys whose break was lost (Win+L, UAC, secure desktop) once they read as up."""
        for kid, (vk, last) in list(self.down.items()):
            if t - last > STALE_AFTER and (vk == VK_PACKET or not is_down(vk)):
                del self.down[kid]

    def clear(self):
        self.down.clear()


def normalize_backend(value):
    """Setting `input_backend` -> "raw" | "poll". Unknown values give "poll" (the default)."""
    return {"raw": "raw", "rawinput": "raw", "poll": "poll", "polling": "poll"}.get(str(value).strip().lower(), "poll")


def _real_register(hwnd):
    rid = RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK, hwnd)
    return bool(_user32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(RAWINPUTDEVICE)))


def registered_keyboard_target():
    """HWND value registered for keyboard Raw Input in this process, or None."""
    n = wt.UINT(8)
    arr = (RAWINPUTDEVICE * 8)()
    got = _user32.GetRegisteredRawInputDevices(ctypes.byref(arr), ctypes.byref(n), ctypes.sizeof(RAWINPUTDEVICE))
    if got == 0xFFFFFFFF:
        return None
    for d in arr[:got]:
        if d.usUsagePage == 1 and d.usUsage == 6:
            return d.hwndTarget or None
    return None


def _real_unregister(hwnd):
    """Remove the keyboard registration only if it still targets our window (a newer source may own it)."""
    if registered_keyboard_target() != hwnd:
        return
    rid = RAWINPUTDEVICE(1, 6, RIDEV_REMOVE, None)
    _user32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(RAWINPUTDEVICE))


class RawKeyboardSource:
    """The "raw" backend: Raw Input keys on an input thread, the rest polled on the Tk thread."""

    name = "raw"

    def __init__(self, api=None, register=None, unregister=None, test_reader=None,
                 move_threshold=input_poll.MOVE_THRESHOLD):
        self.api = api if api is not None else input_poll.SystemApi()
        self.pointer = input_poll.PointerPoller(self.api, move_threshold)
        self.labels_enabled = True            # mirror of settings "letters"; written by the Tk thread
        self.failure = None                   # why raw input is not (or no longer) active; no key data
        self.errors = 0                       # exceptions swallowed in the window procedure
        self.hwnd = None
        self._register = register if register is not None else _real_register
        self._unregister = unregister if unregister is not None else _real_unregister
        self._test_reader = test_reader
        self._queue = collections.deque(maxlen=QUEUE_MAX)
        self._tracker = KeyTracker()        # input thread only
        self._thread_pw = None              # input thread only: last password state it queued
        self._wake = None
        self._thread = None
        self._tid = 0
        self._ready = threading.Event()
        self._ok = False
        self._stopping = False
        self._fallback = None
        self._proc = None                     # keeps the WNDPROC alive while the window exists
        self._buf = RAWINPUT()
        self._buf_size = wt.UINT()
        self._class = "DeskCat.RawInput.%d.%d" % (os.getpid(), next(_class_ids))

    # ------------------------------------------------------------ Tk-thread API
    @property
    def active_backend(self):
        return "poll" if self._fallback is not None else "raw"

    def start(self, wake):
        """Start the input thread; True once the keyboard is registered. False -> use polling."""
        self._wake = wake
        self._stopping = False
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="DeskCatInput", daemon=True)
        self._thread.start()
        if not self._ready.wait(START_TIMEOUT) or not self._ok:
            self.failure = self.failure or "raw input thread did not start"
            self.stop()
            return False
        self.pointer.prime(None, self.api.cursor_pos())
        return True

    def resync(self, now, cursor):
        """After pause/hide/resume: drop queued keys, forget held keys, re-prime the pointer poller."""
        self._queue.clear()
        if self._fallback is not None:
            self._fallback.resync(now, cursor)
        else:
            self.pointer.prime(now, cursor)

    def drain(self, now, cursor):
        if self._fallback is not None:
            self._fallback.labels_enabled = self.labels_enabled
            return self._fallback.drain(now, cursor)
        if self._thread is None or not self._thread.is_alive():
            return self._switch_to_poll(now, cursor)
        out = []
        q = self._queue
        while q:
            ev = q.popleft()
            if ev.kind == "password":
                # The Tk thread is the only writer of pointer.password (= what the app was last told).
                # Never dropped by age; set_password re-emits only a real change.
                out.extend(self.pointer.set_password(ev.on, ev.t))
            elif now - ev.t <= MAX_AGE:   # stale keys are dropped (no old letters after a stall)
                out.append(ev)
        # If a queued password event was lost (queue overflow, resync, stop), the periodic check
        # here re-reports any difference within PASSWORD_INTERVAL, because pointer.password only
        # changes on the Tk thread when an event is actually returned.
        out.extend(self.pointer.poll(now, cursor, self.pointer.read_activity()))
        return out

    def stop(self):
        """Idempotent and bounded: never waits more than STOP_JOIN for the thread."""
        self._stopping = True
        th = self._thread
        if th is not None and th.is_alive():
            if self._tid:
                _user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            th.join(STOP_JOIN)
        self._queue.clear()
        if self._fallback is not None:
            self._fallback.stop()

    def _switch_to_poll(self, now, cursor):
        self.failure = self.failure or "raw input thread exited"
        self._queue.clear()
        fb = input_poll.PollInputSource(api=self.api, move_threshold=self.pointer.move_threshold)
        fb.labels_enabled = self.labels_enabled
        fb.pointer.password = self.pointer.password
        fb.start(None)
        self._fallback = fb
        return fb.drain(now, cursor)

    # ------------------------------------------------------------ input thread
    def _run(self):
        u, k = _user32, _kernel32
        hinst = k.GetModuleHandleW(None)
        hwnd = None
        atom = 0
        registered = False
        timer = 0
        try:
            self._tid = k.GetCurrentThreadId()
            self._proc = WNDPROC(self._wndproc)
            wc = WNDCLASSEXW(cbSize=ctypes.sizeof(WNDCLASSEXW), lpfnWndProc=self._proc,
                                   hInstance=hinst, lpszClassName=self._class)
            atom = u.RegisterClassExW(ctypes.byref(wc))
            if not atom:
                self.failure = "RegisterClassExW failed (error %d)" % ctypes.get_last_error()
                return
            hwnd = u.CreateWindowExW(0, self._class, None, 0, 0, 0, 0, 0, HWND_MESSAGE, None, hinst, None)
            if not hwnd:
                self.failure = "CreateWindowExW failed (error %d)" % ctypes.get_last_error()
                return
            self.hwnd = hwnd
            if not self._register(hwnd):
                self.failure = "RegisterRawInputDevices failed (error %d)" % ctypes.get_last_error()
                return
            registered = True
            timer = u.SetTimer(hwnd, SWEEP_TIMER_ID, SWEEP_MS, None)
            self._ok = True
            self._ready.set()
            msg = wt.MSG()
            while not self._stopping:
                r = u.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r == 0 or r == -1:
                    break
                u.DispatchMessageW(ctypes.byref(msg))
        except Exception as ex:                                  # never key data in the reason
            self.failure = "raw input thread error: %s" % type(ex).__name__
        finally:
            if registered:
                try:
                    self._unregister(hwnd)
                except Exception:
                    pass
            if timer:
                u.KillTimer(hwnd, SWEEP_TIMER_ID)
            if hwnd:
                u.DestroyWindow(hwnd)
            if atom:
                u.UnregisterClassW(self._class, hinst)
            self._tracker.clear()
            self._ready.set()

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_INPUT:
                rec = self._read(lparam)
                if rec is not None:
                    self._on_key(rec[0], rec[1], rec[2], time.perf_counter())
            elif msg == WM_TIMER and wparam == SWEEP_TIMER_ID:
                self._tracker.sweep(time.perf_counter(), self._is_down)
                return 0
            elif msg == WM_TEST_INPUT and self._test_reader is not None:
                rec = self._test_reader(lparam)
                if rec is not None:
                    self._on_key(rec[0], rec[1], rec[2], time.perf_counter())
                return 0
        except Exception:
            self.errors += 1
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)   # WM_INPUT cleanup needs this

    def _read(self, lparam):
        self._buf_size.value = ctypes.sizeof(RAWINPUT)
        r = _user32.GetRawInputData(wt.HANDLE(lparam & _U64), RID_INPUT, ctypes.byref(self._buf),
                                         ctypes.byref(self._buf_size), ctypes.sizeof(RAWINPUTHEADER))
        if r == 0xFFFFFFFF or r < ctypes.sizeof(RAWINPUTHEADER) + ctypes.sizeof(RAWKEYBOARD):
            return None
        return _keyboard_fields(self._buf)

    def _is_down(self, vk):
        try:
            return bool(self.api.get_async_key_state(vk) & input_poll.DOWN)
        except Exception:
            return False

    def _on_key(self, make, flags, vkey, t):
        if not self._tracker.feed(make, flags, vkey, t):
            return
        pw = input_poll.safe_password_focused(self.api)          # every key press (R2 fix)
        if pw != self._thread_pw:            # input-thread-only dedupe; the Tk side owns pointer.password
            self._thread_pw = pw
            self._queue.append(InputEvent("password", t, on=pw))
        label = privacy.redact(privacy.label_for(vkey), self.labels_enabled, pw)   # local pw: never stale
        self._queue.append(InputEvent("key_down", t, label=label))
        wake = self._wake                    # at most one wake() per key press; the Waker coalesces
        if wake is not None and not self._stopping:
            try:
                wake()
            except Exception:                                    # e.g. RuntimeError before mainloop
                pass


def start_input_source(setting, wake, api=None):
    """Start the configured backend; "raw" falls back to "poll" when it cannot start.

    Returns a started source. `source.active_backend` is what runs; `source.failure` says why raw
    input is not in use (None when it is, or when polling was chosen).
    """
    if normalize_backend(setting) == "raw":
        src = RawKeyboardSource(api=api)
        if src.start(wake):
            return src
        fb = input_poll.PollInputSource(api=api)
        fb.failure = src.failure
        fb.start(wake)
        return fb
    src = input_poll.PollInputSource(api=api)
    src.start(wake)
    return src
