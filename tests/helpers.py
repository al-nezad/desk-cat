"""Shared, headless test helpers for Desk Cat (owner: QA). Stable API, stdlib + Pillow only.

Importing this module (tests/__init__.py does it first) isolates the whole test process:
  * APPDATA and LOCALAPPDATA point at a fresh temp dir, so deskcat.config.CFG and
    deskcat.startup.STARTUP_LNK resolve there: the user's settings.json and Startup folder are never touched.
  * tkinter.Tk / tkinter.Toplevel are replaced by subclasses that withdraw() themselves at creation:
    no window is ever mapped (REAL_TK / REAL_TOPLEVEL keep the originals for tests that need them).
  * sys.dont_write_bytecode: no __pycache__ is left in the app dir.
If deskcat.config was imported before this module with a settings path outside the temp dir, import
fails loudly instead of risking the user's settings.

Public API (other roles' tests may rely on these names):
  REPO, DEV_DIR, TEMP_ROOT                 paths (repo root, desk_cat_dev, the isolated temp root)
  settings_file() -> str                   the settings.json path the app uses (inside TEMP_ROOT)
  write_settings(content)                  dict -> JSON; str -> UTF-8 text; bytes -> raw; None -> delete
  read_settings() -> str | None            raw text of the settings file (None if missing)
  broken_settings_dir()                    context manager: every settings save fails inside it
  TimerGuard(real=False)                   context manager: stubs deskcat.win32.winmm, counts calls
                                           (.calls "B"/"E", .depth); real=True forwards to winmm and
                                           ends any period left open on exit
  make_app(settings=...) -> DeskCat        headless app: no tick during construction, no pixels pushed
                                           (app.win.show / app.critter.win.show are PushRecorder)
  close_app(app)                           set_active(False) if active, destroy root (tolerates quit())
  headless_app(settings=...)               context manager = TimerGuard + make_app + close_app, and
                                           asserts the timer is balanced afterwards
  capture_stderr()                         context manager yielding an io.StringIO
  PushRecorder                             callable stand-in for LayeredWindow.show (.calls, .last)
  unmapped()                               context manager: Tk deiconify/lift/focus_force become recorded
                                           no-ops (yields the call list), so code that "shows" a Toplevel
                                           (e.g. SettingsWindow.show) runs fully but nothing is mapped
  visible_windows() -> list[int]           visible top-level HWNDs owned by this process (should be [])
"""
import atexit
import contextlib
import ctypes
import ctypes.wintypes as wt
import io
import json
import os
import shutil
import sys
import tempfile
import time
import tkinter

sys.dont_write_bytecode = True

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEV_DIR = os.environ.get("DESKCAT_DEV_DIR", r"C:\PC\desk_cat_dev")
REAL_TK, REAL_TOPLEVEL = tkinter.Tk, tkinter.Toplevel
_UNSET = object()


def _isolate():
    root = os.environ.get("DESKCAT_TEST_ROOT")
    if root and os.path.isdir(root) and os.environ.get("APPDATA", "").startswith(root):
        return root                                         # already isolated in this process tree
    root = tempfile.mkdtemp(prefix="deskcat_tests_")
    for var, sub in (("APPDATA", "Roaming"), ("LOCALAPPDATA", "Local")):
        os.environ[var] = os.path.join(root, sub)
        os.makedirs(os.environ[var], exist_ok=True)
    os.environ["DESKCAT_TEST_ROOT"] = root
    atexit.register(shutil.rmtree, root, True)
    return root


TEMP_ROOT = _isolate()
if REPO not in sys.path:
    sys.path.insert(0, REPO)


class _HiddenTk(REAL_TK):
    live = []

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.withdraw()
        _HiddenTk.live.append(self)


class _HiddenToplevel(REAL_TOPLEVEL):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.withdraw()


tkinter.Tk, tkinter.Toplevel = _HiddenTk, _HiddenToplevel

_cfg = sys.modules.get("deskcat.config")
if _cfg is not None and not os.path.abspath(_cfg.CFG).startswith(os.path.abspath(TEMP_ROOT)):
    raise RuntimeError("deskcat.config was imported before tests.helpers; settings path %r is not isolated"
                       % _cfg.CFG)

import deskcat.config as config  # noqa: E402  (must follow the isolation above)
import deskcat.win32 as win32  # noqa: E402
from deskcat.app import DeskCat  # noqa: E402


# ------------------------------------------------------------------ settings
def settings_file():
    return config.CFG


def write_settings(content):
    path = settings_file()
    if content is None:
        if os.path.exists(path):
            os.remove(path)
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(content, dict):
        content = json.dumps(content, indent=2)
    if isinstance(content, str):
        content = content.encode("utf-8")
    with open(path, "wb") as f:
        f.write(content)


def read_settings():
    try:
        with open(settings_file(), "rb") as f:
            return f.read().decode("utf-8", "replace")
    except FileNotFoundError:
        return None


@contextlib.contextmanager
def broken_settings_dir():
    """Point the settings path below a regular *file*, so creating the dir and writing both fail."""
    blocker = tempfile.mkstemp(prefix="blocker_", dir=TEMP_ROOT)
    os.close(blocker[0])
    saved = config.CFG_DIR, config.CFG
    config.CFG_DIR = os.path.join(blocker[1], "DeskCat")
    config.CFG = os.path.join(config.CFG_DIR, "settings.json")
    try:
        yield config.CFG
    finally:
        config.CFG_DIR, config.CFG = saved
        os.remove(blocker[1])


# ------------------------------------------------------------------ timer
class TimerGuard:
    """Replaces deskcat.win32.winmm (the attribute every module calls through) while active."""

    def __init__(self, real=False):
        self.real, self.calls, self.depth, self._saved = real, [], 0, None

    def timeBeginPeriod(self, ms):
        self.calls.append("B")
        self.depth += 1
        return self._saved.timeBeginPeriod(ms) if self.real else 0

    def timeEndPeriod(self, ms):
        self.calls.append("E")
        self.depth -= 1
        return self._saved.timeEndPeriod(ms) if self.real else 0

    def __enter__(self):
        self._saved, win32.winmm = win32.winmm, self
        return self

    def __exit__(self, *exc):
        if self.real:
            while self.depth > 0:
                self.timeEndPeriod(1)
        win32.winmm = self._saved
        return False


# ------------------------------------------------------------------ app
class PushRecorder:
    """Stand-in for LayeredWindow.show: records (size, x, y) and keeps the last image."""

    def __init__(self):
        self.calls, self.last = [], None

    def __call__(self, img, x, y):
        self.calls.append((img.size, x, y))
        self.last = img


def make_app(settings=_UNSET):
    """Construct DeskCat headless. settings: as write_settings(); omitted = leave the file as it is."""
    if settings is not _UNSET:
        write_settings(settings)
    before = len(_HiddenTk.live)
    real_tick = DeskCat.__dict__.get("tick")
    DeskCat.tick = lambda self: None                    # no poll / frame push / set_active in __init__
    try:
        app = DeskCat()
    except BaseException:
        for root in _HiddenTk.live[before:]:            # don't leak half-built roots
            with contextlib.suppress(Exception):
                root.destroy()
        raise
    finally:
        if real_tick is None:
            del DeskCat.tick
        else:
            DeskCat.tick = real_tick
        del _HiddenTk.live[before:]
    app.win.show = PushRecorder()
    app.critter.win.show = PushRecorder()
    return app


def close_app(app):
    with contextlib.suppress(Exception):
        if getattr(app, "active", False):
            app.set_active(False)
    with contextlib.suppress(tkinter.TclError):
        app.root.destroy()


@contextlib.contextmanager
def headless_app(settings=_UNSET):
    with TimerGuard() as timer:
        app = make_app(settings)
        try:
            yield app
        finally:
            close_app(app)
    if timer.depth != 0:
        raise AssertionError("timeBeginPeriod/timeEndPeriod unbalanced: %s" % "".join(timer.calls))


@contextlib.contextmanager
def capture_stderr():
    buf, saved = io.StringIO(), sys.stderr
    sys.stderr = buf
    try:
        yield buf
    finally:
        sys.stderr = saved


def now():
    return time.perf_counter()


@contextlib.contextmanager
def unmapped():
    """Run code that shows Tk windows without mapping anything (and without stealing focus)."""
    calls = []
    patched = [(tkinter.Wm, "deiconify"), (tkinter.Wm, "wm_deiconify"), (tkinter.Misc, "lift"),
               (tkinter.Misc, "tkraise"), (tkinter.Misc, "focus_force")]
    saved = [(cls, name, cls.__dict__[name]) for cls, name in patched]
    for cls, name in patched:
        setattr(cls, name, lambda self, *a, _n=name, **kw: calls.append((_n, str(self))))
    try:
        yield calls
    finally:
        for cls, name, fn in saved:
            setattr(cls, name, fn)


def visible_windows():
    user32 = ctypes.windll.user32
    pid, found = os.getpid(), []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(h, _):
        p = wt.DWORD()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(h), ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(ctypes.c_void_p(h)):
            found.append(h)
        return True
    user32.EnumWindows(proc(cb), 0)
    return found
