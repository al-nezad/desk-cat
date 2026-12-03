"""CI smoke test for the Windows exe.

Starts the exe and passes only if, within the timeout, a process running that exe owns a visible cat window:
- ex-style WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST and NOT WS_EX_TRANSPARENT (that is the mouse),
- at least MIN_SIDE x MIN_SIDE pixels, i.e. a real frame was pushed with UpdateLayeredWindow. The Tk root
  starts at 10x10, so a build whose renderer raises every frame (the "frame error" spin) stays tiny and fails,
- per-monitor DPI aware (awareness 2), read from the window's DPI context and printed with the process's own
  value. A manifest that pins the exe to system-DPI awareness makes SetProcessDpiAwareness fail silently, which
  would break coordinates on mixed-DPI setups (report 01, R2).
The embedded manifest's DPI settings are printed first (packaging/print_manifest.py; nothing is run for that).
It must still be there 3 s later. A windowed PyInstaller exe that crashes shows an ordinary error dialog
instead, so a live process alone is not enough. The onefile bootloader runs the app in a child process, so
windows are matched by executable path, not by PID.
"""
import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import print_manifest  # noqa: E402  (same folder; reads the exe's manifest without running it)

TIMEOUT = 30
MIN_SIDE = 100                                         # Mini is 105x109; Normal (CI default) is 194x201
WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_TRANSPARENT = 0x80000, 0x80, 0x8, 0x20
WANT = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
AWARENESS = {-1: "invalid", 0: "unaware", 1: "system-aware", 2: "per-monitor"}

u, k32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
u.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
u.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.RECT)]
u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.DWORD)]
u.IsWindowVisible.argtypes = [ctypes.c_void_p]
k32.OpenProcess.restype = ctypes.c_void_p
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.c_wchar_p, ctypes.POINTER(wt.DWORD)]
k32.CloseHandle.argtypes = [ctypes.c_void_p]
EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)


def image_path(pid):
    h = k32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    buf, n = ctypes.create_unicode_buffer(1024), wt.DWORD(1024)
    ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
    k32.CloseHandle(h)
    return buf.value if ok else ""


def window_dpi_awareness(hwnd):
    """Awareness of the window's DPI context (Windows 10 1607+), or None if the API is missing."""
    try:
        get_ctx, get_aw = u.GetWindowDpiAwarenessContext, u.GetAwarenessFromDpiAwarenessContext
    except AttributeError:
        return None
    get_ctx.restype, get_ctx.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    get_aw.restype, get_aw.argtypes = ctypes.c_int, [ctypes.c_void_p]
    ctx = get_ctx(hwnd)
    return get_aw(ctx) if ctx else None


def process_dpi_awareness(pid):
    """shcore.GetProcessDpiAwareness of another process (needs PROCESS_QUERY_INFORMATION), or None."""
    try:
        sh = ctypes.WinDLL("shcore")
    except OSError:
        return None
    sh.GetProcessDpiAwareness.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
    for access in (0x0400, 0x1000):                   # PROCESS_QUERY_INFORMATION, then LIMITED
        h = k32.OpenProcess(access, False, pid)
        if not h:
            continue
        v = ctypes.c_int(-1)
        hr = sh.GetProcessDpiAwareness(h, ctypes.byref(v))
        k32.CloseHandle(h)
        if hr == 0:
            return v.value
    return None


def window_info(hwnd):
    r = wt.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    pid = wt.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return dict(hwnd=hwnd, pid=pid.value, ex=u.GetWindowLongPtrW(hwnd, -20) & 0xFFFFFFFF,
                w=r.right - r.left, h=r.bottom - r.top)


def exe_windows(exe):
    want_path, found = exe.lower(), []

    def cb(hwnd, _):
        pid = wt.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if u.IsWindowVisible(hwnd) and image_path(pid.value).lower() == want_path:
            found.append(window_info(hwnd))
        return True

    u.EnumWindows(EnumProc(cb), 0)
    return found


def is_cat(info):
    return info["ex"] & WANT == WANT and not info["ex"] & WS_EX_TRANSPARENT


def full_size(info):
    return info["w"] >= MIN_SIDE and info["h"] >= MIN_SIDE


def describe(info):
    return "hwnd=%#x pid=%d ex=%#x size=%dx%d" % (info["hwnd"] or 0, info["pid"], info["ex"], info["w"], info["h"])


def main(exe):
    for line in print_manifest.summary(exe):          # before launch: what the embedded manifest declares
        print(line)
    proc = subprocess.Popen([exe])
    seen, cat = [], None
    try:
        end = time.time() + TIMEOUT
        while time.time() < end:
            seen = exe_windows(exe)
            cat = next((i for i in seen if is_cat(i) and full_size(i)), None)
            if cat:
                break
            time.sleep(0.5)
        time.sleep(3)                                  # keep it running a moment: a crash after start-up fails too
        later = [i for i in exe_windows(exe) if is_cat(i) and full_size(i)]
        win_aw = window_dpi_awareness(cat["hwnd"]) if cat else None
        proc_aw = process_dpi_awareness(cat["pid"]) if cat else None
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)

    print("windows seen:", [describe(i) for i in seen] or "none")
    if cat:
        print("cat window:", describe(cat))
        print("DPI awareness: window context = %s, process = %s" % (AWARENESS.get(win_aw, win_aw),
                                                                     AWARENESS.get(proc_aw, proc_aw)))
    problems = []
    if not cat:
        small = [i for i in seen if is_cat(i)]
        problems.append("no cat window (layered + toolwindow + topmost, not transparent) of at least %dx%d"
                        % (MIN_SIDE, MIN_SIDE) + (" (one exists but is only %dx%d: no frame was pushed)"
                                                  % (small[0]["w"], small[0]["h"]) if small else ""))
    elif not later:
        problems.append("cat window disappeared within 3 s")
    awareness = win_aw if win_aw is not None else proc_aw
    if cat and awareness != 2:
        problems.append("exe is not per-monitor DPI aware (awareness %s)" % AWARENESS.get(awareness, awareness))
    for p in problems:
        print("FAIL:", p)
    print("PASS" if not problems else "FAIL")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
