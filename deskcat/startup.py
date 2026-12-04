"""Start with Windows: a `Desk Cat.lnk` in the user's Startup folder.

- The shortcut is written by a child PowerShell (`WScript.Shell.CreateShortcut`). Under Microsoft Store
  Python, the child's write lands in the real Startup folder (verified before Phase 1); a write from this
  Python process itself would be virtualized into the package's private AppData.
- PowerShell is started by its full System32 path (no PATH lookup), without a window, off the UI thread.
- Frozen exe (PyInstaller): target = sys.executable, no argument, Start-in = the exe's folder (never the
  temporary _MEI folder). Source run: pythonw.exe next to sys.executable, argument = the entry script.
- Values reach PowerShell only through environment variables, never through the command text.

Threading: `set_enabled_async` runs on a daemon thread and calls `done(ok, error)` ON THAT THREAD. The
caller must hand the result to the Tk thread (AppController.call_soon); `done` must never touch Tk.
"""
import os
import subprocess
import sys
import threading

from . import win32
from .paths import ENTRY

_STARTUP_REL = r"Microsoft\Windows\Start Menu\Programs\Startup"
LNK_NAME = "Desk Cat.lnk"


def startup_dir(environ=None, known_folder=None):
    """The user's Startup folder, always absolute ("" only if nothing at all can be resolved).

    1. If APPDATA is set, absolute and differs from the shell's real Roaming folder, the process has redirected
       it (the test harness does this; config.CFG follows APPDATA too): use the Startup folder under APPDATA.
    2. Otherwise SHGetKnownFolderPath(FOLDERID_Startup): honours a redirected Startup folder.
    3. Fallbacks: under APPDATA if absolute, then under ~ (AppData Roaming). Never a CWD-relative path."""
    env = os.environ if environ is None else environ
    known = win32.known_folder if known_folder is None else known_folder
    appdata = env.get("APPDATA", "")
    roaming = known(win32.FOLDERID_RoamingAppData)
    norm = lambda p: os.path.normcase(os.path.normpath(p))                       # noqa: E731
    if os.path.isabs(appdata) and not (roaming and norm(appdata) == norm(roaming)):
        return os.path.join(appdata, _STARTUP_REL)
    for cand in (known(win32.FOLDERID_Startup),
                 os.path.join(appdata, _STARTUP_REL) if os.path.isabs(appdata) else None,
                 os.path.expanduser(os.path.join("~", "AppData", "Roaming", _STARTUP_REL))):
        if cand and os.path.isabs(cand):
            return cand
    return ""


_dir = startup_dir()
STARTUP_LNK = os.path.join(_dir, LNK_NAME) if _dir else ""      # "" = unknown: is_enabled() False, apply() refuses
CREATE_NO_WINDOW = 0x08000000
TIMEOUT = 30                                        # seconds; PowerShell cold start is ~0.3-2 s

_PS_CREATE = ("$ErrorActionPreference='Stop';"
              "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:DESKCAT_LNK);"
              "$s.TargetPath=[string]$env:DESKCAT_TGT;$s.Arguments=[string]$env:DESKCAT_ARG;"
              "$s.WorkingDirectory=[string]$env:DESKCAT_WD;$s.Save()")
_PS_REMOVE = "$ErrorActionPreference='Stop';Remove-Item -LiteralPath $env:DESKCAT_LNK -Force"
_PS_READ = ("$ErrorActionPreference='Stop';$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:DESKCAT_LNK);"
            "[Console]::Out.Write($s.TargetPath+[char]10+$s.Arguments+[char]10+$s.WorkingDirectory)")
_lock = threading.Lock()                            # one shortcut operation at a time


def powershell_exe():
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    return os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")


def shortcut_spec(entry=None, frozen=None, executable=None):
    """(target, arguments, working_dir) for the shortcut."""
    entry = entry or ENTRY
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    exe = os.path.abspath(executable or sys.executable)
    if frozen:
        return exe, "", os.path.dirname(exe)
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    entry = os.path.abspath(entry)
    return (pyw if os.path.exists(pyw) else exe), '"%s"' % entry, os.path.dirname(entry)


def relaunch_command(entry=None, frozen=None, executable=None):
    """Command line that starts this program, e.g. for win32.set_window_app_id(relaunch_command=...)."""
    tgt, arg, _ = shortcut_spec(entry, frozen, executable)
    return ('"%s" %s' % (tgt, arg)).strip()


def is_enabled(lnk=None):
    return os.path.exists(lnk or STARTUP_LNK)


def _run_ps(script, lnk, extra=None, timeout=TIMEOUT):
    ps = powershell_exe()
    if not os.path.exists(ps):
        return False, "powershell.exe not found at %s" % ps, ""
    env = {**os.environ, "DESKCAT_LNK": lnk, **(extra or {})}
    try:
        r = subprocess.run([ps, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                           creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as ex:
        return False, "%s: %s" % (type(ex).__name__, ex), ""
    out = r.stdout.decode("utf-8", "replace")
    if r.returncode != 0:
        lines = [ln for ln in r.stderr.decode("utf-8", "replace").splitlines() if ln.strip()]
        return False, ("powershell exit %d: %s" % (r.returncode, lines[0] if lines else ""))[:300], out
    return True, None, out


def apply(on, entry=None, lnk=None, frozen=None, executable=None, timeout=TIMEOUT):
    """Create or remove the shortcut (blocking; use set_enabled_async from the UI). Returns (ok, error)."""
    lnk = lnk or STARTUP_LNK
    if not os.path.isabs(lnk):
        return False, "Startup folder could not be resolved"
    with _lock:
        if on:
            tgt, arg, wd = shortcut_spec(entry, frozen, executable)
            ok, err, _ = _run_ps(_PS_CREATE, lnk, {"DESKCAT_TGT": tgt, "DESKCAT_ARG": arg, "DESKCAT_WD": wd},
                                 timeout)
            if ok and not os.path.exists(lnk):
                ok, err = False, "shortcut not found after Save()"
            return ok, err
        if not os.path.exists(lnk):
            return True, None
        try:
            os.remove(lnk)                          # today's path (desk_cat.pyw 548)
        except OSError:
            pass
        if os.path.exists(lnk):                     # still there (virtualized view, locked): ask PowerShell
            ok, err, _ = _run_ps(_PS_REMOVE, lnk, timeout=timeout)
            if not ok:
                return False, err
        gone = not os.path.exists(lnk)
        return gone, (None if gone else "shortcut still present")


def set_enabled(on):
    """Synchronous (v1.0.2 API, used by app.toggle_startup): create or remove the shortcut and return whether
    it exists afterwards. Blocks on PowerShell for ~0.3-2 s; prefer set_enabled_async from the UI."""
    apply(on)
    return is_enabled()


def set_enabled_async(on, done=None, entry=None, lnk=None, frozen=None, executable=None):
    """Non-blocking apply(). `done(ok, error)` runs on the worker thread (never touch Tk in it)."""
    def work():
        try:
            ok, err = apply(on, entry, lnk, frozen, executable)
        except Exception as ex:                     # never let the worker die silently
            ok, err = False, "%s: %s" % (type(ex).__name__, ex)
        if done is not None:
            done(ok, err)

    t = threading.Thread(target=work, name="DeskCat-startup", daemon=True)
    t.start()
    return t


def read_shortcut(lnk=None, timeout=TIMEOUT):
    """(target, arguments, working_dir) of an existing shortcut, or None. Blocking (spawns PowerShell)."""
    lnk = lnk or STARTUP_LNK
    if not os.path.exists(lnk):
        return None
    ok, _, out = _run_ps(_PS_READ, lnk, timeout=timeout)
    if not ok:
        return None
    parts = out.split("\n")
    return tuple((parts + ["", "", ""])[:3])


def is_current(entry=None, lnk=None, frozen=None, executable=None):
    """True if the shortcut exists and still points at this program (False after the exe was moved)."""
    cur = read_shortcut(lnk)
    if cur is None:
        return False
    tgt, arg, _ = shortcut_spec(entry, frozen, executable)
    return same_path(cur[0], tgt) and cur[1] == arg


def same_path(a, b):
    """Path equality that survives case, separators and 8.3 short names (RUNNER~1 vs runneradmin)."""
    norm = lambda p: os.path.normcase(os.path.realpath(p))                       # noqa: E731
    return norm(a) == norm(b)
