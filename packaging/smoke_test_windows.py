"""CI smoke test for the Windows exe.

Starts the exe and passes only if, within the timeout, a process running that exe owns a
visible window with WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST (the cat window).
A windowed PyInstaller exe that crashes shows an ordinary error dialog instead, so a live
process alone is not enough. The onefile bootloader runs the app in a child process, so
windows are matched by executable path, not by PID.
"""
import ctypes
import ctypes.wintypes as wt
import subprocess
import sys
import time

EXE = sys.argv[1]
TIMEOUT = 30
WANT = 0x00080000 | 0x00000080 | 0x00000008          # WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST

u, k32 = ctypes.windll.user32, ctypes.windll.kernel32
u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
u.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
k32.OpenProcess.restype = ctypes.c_void_p
EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)


def image_path(pid):
    h = k32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    buf, n = ctypes.create_unicode_buffer(1024), wt.DWORD(1024)
    ok = k32.QueryFullProcessImageNameW(ctypes.c_void_p(h), 0, buf, ctypes.byref(n))
    k32.CloseHandle(ctypes.c_void_p(h))
    return buf.value if ok else ""


def cat_windows():
    want_path = EXE.lower()
    found = []

    def cb(hwnd, _):
        pid = wt.DWORD()
        u.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        if u.IsWindowVisible(ctypes.c_void_p(hwnd)) and image_path(pid.value).lower() == want_path:
            found.append(u.GetWindowLongPtrW(hwnd, -20))   # GWL_EXSTYLE
        return True

    u.EnumWindows(EnumProc(cb), 0)
    return found


proc = subprocess.Popen([EXE])
ok, styles = False, []
try:
    end = time.time() + TIMEOUT
    while time.time() < end:
        styles = cat_windows()
        if any(s & WANT == WANT for s in styles):
            ok = True
            break
        time.sleep(0.5)
    time.sleep(3)                                      # keep it running a moment: a crash after start-up fails too
    ok = ok and any(s & WANT == WANT for s in cat_windows())
finally:
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)

print("window ex-styles seen:", [hex(s) for s in styles])
print("PASS" if ok else "FAIL: no cat window (layered + toolwindow + topmost) appeared")
sys.exit(0 if ok else 1)
