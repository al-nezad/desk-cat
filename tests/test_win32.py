"""Unit tests for deskcat/win32.py (non-visual). Safe to run anywhere:
- never calls the real Shell_NotifyIconW (win32.shell32 is replaced by a recorder for tray tests),
- windows created here are hidden host windows (never shown) or a withdrawn Tk root,
- no input injection, no files written.
Run: python -m unittest discover -s tests -t .   (from the repo root)
"""
import ctypes
import ctypes.wintypes as wt
import os
import random
import sys
import threading
import time
import tempfile
import tkinter as tk
import unittest

from PIL import Image

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="deskcat_w32test_env_")      # before any app import
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from deskcat import paths, startup, win32  # noqa: E402

X64 = ctypes.sizeof(ctypes.c_void_p) == 8
TMP_MISSING = os.path.join(tempfile.gettempdir(), "deskcat_no_such_dir_%d" % os.getpid())


def wait_for(pred, timeout=2.0):
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        if pred():
            return True
        time.sleep(0.005)
    return pred()


def old_clamp(x, y, w, h, vx, vy, vw, vh):              # desk_cat.pyw 481-486, verbatim logic
    return max(vx - w // 2, min(x, vx + vw - w // 2)), max(vy, min(y, vy + vh - h // 3))


SYSTEM_KINDS = {"display", "workarea", "theme", "endsession",   # real broadcasts may add these at any time
                "lock", "unlock", "display_off", "display_on"}  # (display_on is also sent once at start)


def own(events):
    """Events this test caused: the host window is top-level, so real system broadcasts
    (WM_DISPLAYCHANGE / WM_SETTINGCHANGE from other apps) can reach it during a test."""
    return [e for e in events if e.kind not in SYSTEM_KINDS]


def queued(host):
    with host._qlock:
        return list(host._q)


class Recorder:
    """Collects events; checks on_event runs on the thread that calls pump()."""

    def __init__(self):
        self.events, self.threads = [], []
        self.woken = threading.Event()
        self.wake_threads = []

    def on_event(self, ev):
        self.events.append(ev)
        self.threads.append(threading.get_ident())

    def wake(self):
        self.wake_threads.append(threading.get_ident())
        self.woken.set()


class FakeShell:
    """Stands in for shell32: records Shell_NotifyIconW calls, never touches the real tray."""

    def __init__(self, result=True):
        self.calls, self.result = [], result

    def Shell_NotifyIconW(self, op, pnid):
        nid = pnid._obj
        self.calls.append(dict(op=op, cb=nid.cbSize, hwnd=nid.hWnd, uid=nid.uID, flags=nid.uFlags,
                               msg=nid.uCallbackMessage, icon=nid.hIcon, tip=nid.szTip, ver=nid.uVersion,
                               info_title=nid.szInfoTitle, info=nid.szInfo, info_flags=nid.dwInfoFlags,
                               balloon_icon=nid.hBalloonIcon))
        return self.result

    def ops(self):
        return [c["op"] for c in self.calls]


def icon_image(size=20, alpha=128, value=200):
    return Image.new("RGBA", (size, size), (value, value // 2, 10, alpha))


class TestDeclarations(unittest.TestCase):
    @unittest.skipUnless(X64, "sizes are for 64-bit Python")
    def test_struct_sizes(self):
        self.assertEqual(ctypes.sizeof(win32.NOTIFYICONDATAW), 976)
        self.assertEqual(ctypes.sizeof(win32.ICONINFO), 32)
        self.assertEqual(ctypes.sizeof(win32.MONITORINFO), 40)
        self.assertEqual(ctypes.sizeof(win32.WNDCLASSW), 72)
        self.assertEqual(ctypes.sizeof(win32.MSG), 48)
        self.assertEqual(ctypes.sizeof(win32.GUITHREADINFO), 72)
        self.assertEqual(ctypes.sizeof(win32.BITMAPINFOHEADER), 40)

    def test_every_new_function_is_declared(self):
        names = {win32._user32x: "EnumDisplayMonitors GetMonitorInfoW MonitorFromPoint RegisterClassW "
                                 "CreateWindowExW DestroyWindow DefWindowProcW GetMessageW TranslateMessage "
                                 "DispatchMessageW PostMessageW PostQuitMessage RegisterWindowMessageW SetTimer "
                                 "KillTimer FindWindowW GetWindowThreadProcessId AllowSetForegroundWindow "
                                 "CreateIconIndirect DestroyIcon ShowWindow SetForegroundWindow "
                                 "GetForegroundWindow GetDpiForWindow GetDpiForSystem IsWindowVisible",
                 win32.user32: "GetDC GetParent GetWindowLongPtrW SetWindowLongPtrW GetClassNameW SetWindowPos "
                               "UpdateLayeredWindow GetGUIThreadInfo ReleaseDC",
                 win32.gdi32: "CreateCompatibleDC CreateDIBSection SelectObject DeleteObject DeleteDC",
                 win32._gdi32x: "CreateDIBSection CreateBitmap DeleteObject",
                 win32.kernel32: "CloseHandle GetModuleHandleW",
                 win32.shell32: "Shell_NotifyIconW"}
        for dll, fns in names.items():
            for n in fns.split():
                with self.subTest(fn=n):
                    self.assertIsNotNone(getattr(dll, n).argtypes, n)

    def test_hot_path_declarations_unchanged_from_v102(self):
        # per-poll calls keep v1.0.2's cost: no argtypes, no use_last_error on user32/gdi32/winmm
        for n in ("GetAsyncKeyState", "GetCursorPos", "GetLastInputInfo", "GetSystemMetrics",
                  "SystemParametersInfoW"):
            self.assertIsNone(getattr(win32.user32, n).argtypes, n)
        self.assertIs(win32.user32.GetAsyncKeyState.restype, ctypes.c_short)
        self.assertIsNone(win32.winmm.timeBeginPeriod.argtypes)
        self.assertFalse(win32.user32._FuncPtr._flags_ & ctypes._FUNCFLAG_USE_LASTERROR)
        self.assertFalse(win32.gdi32._FuncPtr._flags_ & ctypes._FUNCFLAG_USE_LASTERROR)
        self.assertTrue(win32.kernel32._FuncPtr._flags_ & ctypes._FUNCFLAG_USE_LASTERROR)

    def test_entry_style_mutex_check_still_works(self):
        # desk_cat.pyw main(): kernel32.CreateMutexW(...) then kernel32.GetLastError() == 183
        name = "DeskCat.TestEntryMutex.%d" % os.getpid()
        h1 = win32.kernel32.CreateMutexW(None, False, name)
        h2 = win32.kernel32.CreateMutexW(None, False, name)
        self.assertEqual(win32.kernel32.GetLastError(), 183)
        win32.kernel32.CloseHandle(h2)
        win32.kernel32.CloseHandle(h1)

    def test_global_windll_untouched(self):
        # declarations are on private WinDLL objects; the bench tools' ctypes.windll stays as it was
        self.assertIsNone(ctypes.windll.user32.CreateWindowExW.argtypes)
        self.assertIsNone(ctypes.windll.shell32.Shell_NotifyIconW.argtypes)

    def test_handles_round_trip_64bit(self):
        self.assertEqual(win32.HWND_TOPMOST.value, ctypes.c_void_p(-1).value)
        self.assertEqual(ctypes.sizeof(wt.LPARAM), ctypes.sizeof(ctypes.c_void_p))


class TestClamp(unittest.TestCase):
    def test_single_monitor_matches_old_clamp(self):
        rnd = random.Random(7)
        for _ in range(3000):
            mon = (rnd.randint(-3000, 3000), rnd.randint(-2000, 2000))
            mw, mh = rnd.randint(800, 4000), rnd.randint(600, 2500)
            w, h = rnd.randint(50, 400), rnd.randint(50, 400)
            x, y = rnd.randint(-6000, 8000), rnd.randint(-5000, 6000)
            rect = (mon[0], mon[1], mon[0] + mw, mon[1] + mh)
            self.assertEqual(win32.clamp_to_visible((x, y, w, h), [rect]),
                             old_clamp(x, y, w, h, mon[0], mon[1], mw, mh))

    def test_dead_zone_is_left(self):
        mons = [(0, 0, 1920, 1080), (1920, 0, 4480, 1440)]          # 1080p left, 1440p right
        x, y = win32.clamp_to_visible((100, 1300, 194, 201), mons)  # in the virtual box, on no monitor
        self.assertEqual((x, y), (100, 1080 - 201 // 3))
        vx, vy = old_clamp(100, 1300, 194, 201, 0, 0, 4480, 1440)
        self.assertEqual((vx, vy), (100, 1300))                     # the old code left it invisible

    def test_unplugged_monitor(self):
        x, y = win32.clamp_to_visible((3000, 500, 194, 201), [(0, 0, 1920, 1080)])
        self.assertEqual((x, y), (1920 - 97, 500))

    def test_left_monitor_negative_coordinates(self):
        mons = [(0, 0, 1920, 1080), (-2560, -200, 0, 1240)]
        self.assertEqual(win32.clamp_to_visible((-1500, 900, 194, 201), mons), (-1500, 900))

    def test_straddling_keeps_position(self):
        mons = [(0, 0, 1920, 1080), (1920, 0, 3840, 1080)]
        self.assertEqual(win32.clamp_to_visible((1850, 400, 194, 201), mons), (1850, 400))

    def test_no_monitors(self):
        self.assertEqual(win32.clamp_to_visible((5, 6, 7, 8), []), (5, 6))

    def test_real_monitors(self):
        mons = win32.monitor_rects()
        self.assertGreaterEqual(len(mons), 1)
        self.assertEqual(sum(m.primary for m in mons), 1)
        for m in mons:
            self.assertTrue(m.rect[0] <= m.work[0] < m.work[2] <= m.rect[2])
            self.assertGreaterEqual(m.dpi, 96)
        prim = next(m for m in mons if m.primary)
        cx, cy = (prim.rect[0] + prim.rect[2]) // 2, (prim.rect[1] + prim.rect[3]) // 2
        self.assertEqual(win32.work_area_for_point(cx, cy), win32.work_area())
        far = win32.work_area_for_point(10 ** 6, 10 ** 6)                       # nearest monitor
        self.assertIn(far, [m.work for m in mons])
        self.assertEqual(win32.clamp_to_visible((cx, cy, 100, 100)), (cx, cy))

    def test_tray_icon_size(self):
        s = win32.tray_icon_size()
        self.assertTrue(16 <= s <= 64, s)


class TestIcons(unittest.TestCase):
    def test_straight_alpha_preserved(self):
        gdi = ctypes.WinDLL("gdi32")
        usr = ctypes.WinDLL("user32")
        usr.GetIconInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(win32.ICONINFO)]
        gdi.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p,
                                  ctypes.c_void_p, ctypes.c_uint]
        gdi.DeleteObject.argtypes = [ctypes.c_void_p]
        usr.GetDC.restype = ctypes.c_void_p
        usr.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        h = win32.hicon_from_image(icon_image(20, alpha=128, value=200))
        self.assertTrue(h)
        ii = win32.ICONINFO()
        self.assertTrue(usr.GetIconInfo(h, ctypes.byref(ii)))
        bi = win32.BITMAPINFOHEADER(biSize=40, biWidth=20, biHeight=-20, biPlanes=1, biBitCount=32)
        buf = ctypes.create_string_buffer(20 * 20 * 4)
        dc = usr.GetDC(None)
        try:
            self.assertEqual(gdi.GetDIBits(dc, ii.hbmColor, 0, 20, buf, ctypes.byref(bi), 0), 20)
        finally:
            usr.ReleaseDC(None, dc)
            gdi.DeleteObject(ii.hbmColor)
            gdi.DeleteObject(ii.hbmMask)
        b, g, r, a = buf.raw[:4]
        self.assertEqual((r, g, b, a), (200, 100, 10, 128))                     # not premultiplied
        self.assertTrue(win32._user32x.DestroyIcon(h))

    def test_rgb_image_and_bad_length(self):
        h = win32.hicon_from_image(Image.new("RGB", (16, 16), (1, 2, 3)))
        self.assertTrue(win32._user32x.DestroyIcon(h))
        with self.assertRaises(ValueError):
            win32.hicon_from_bgra(16, 16, b"\0" * 10)


class FakeGdi:
    """gdi32 stand-in whose CreateDIBSection fails."""

    def __init__(self, real):
        self.real, self.deleted = real, []

    def CreateDIBSection(self, *a):
        return None

    def DeleteObject(self, h):
        self.deleted.append(h)
        return True

    def __getattr__(self, name):
        return getattr(self.real, name)


class TestLayeredWindow(unittest.TestCase):
    def test_alloc_and_close(self):
        lw = win32.LayeredWindow(None)
        lw._alloc(120, 80)
        self.assertEqual(lw.size, (120, 80))
        self.assertTrue(lw.bits.value)
        self.assertFalse(lw.show(Image.new("RGBA", (120, 80), (1, 2, 3, 4)), 0, 0))   # no real layered hwnd
        lw.close()
        self.assertIsNone(lw.mem)

    def test_dib_failure_raises_and_keeps_old_bitmap(self):
        lw = win32.LayeredWindow(None)
        lw._alloc(50, 50)
        old = (lw.bmp, lw.bits.value, lw.size)
        real = win32._gdi32x
        win32._gdi32x = FakeGdi(real)
        try:
            with self.assertRaises(OSError):
                lw.show(Image.new("RGBA", (60, 60)), 0, 0)                     # raises before any memmove
            self.assertEqual((lw.bmp, lw.bits.value, lw.size), old)
        finally:
            win32._gdi32x = real
        lw.close()


class TestHostWindow(unittest.TestCase):
    def test_coalescing_keeps_one_latest_event_per_kind(self):
        # deterministic: no window, _emit called directly as the host thread would
        rec = Recorder()
        host = win32.HostWindow(rec.on_event, rec.wake)
        host._emit("display", 1, 1)
        host._emit("workarea")
        host._emit("select", 5, 6)
        host._emit("display", 2, 2)                                               # not adjacent to the first
        host._emit("select", 7, 8)                                                # select is never coalesced
        host._emit("theme")
        host._emit("theme")
        self.assertEqual([tuple(e) for e in queued(host)],
                         [("workarea", 0, 0), ("select", 5, 6), ("display", 2, 2), ("select", 7, 8),
                          ("theme", 0, 0)])
        self.assertEqual(len(rec.wake_threads), 1)                                # one wake until pumped
        self.assertEqual(host.pump(), 5)
        self.assertEqual(queued(host), [])
        host._emit("display", 3, 3)
        self.assertEqual(len(rec.wake_threads), 2)                                # pumped: next event wakes again

    def test_session_and_power_pairs_keep_latest(self):
        host = win32.HostWindow(lambda e: None, lambda: None)
        for kind in ("lock", "select", "unlock", "display_off", "display_on", "lock", "display_off"):
            host._emit(kind, 1 if kind == "select" else 0)
        self.assertEqual([e.kind for e in queued(host)], ["select", "lock", "display_off"])
        host.pump()
        host._emit("unlock")
        host._emit("menu", 3, 4)
        host._emit("display_on")
        self.assertEqual([e.kind for e in queued(host)], ["unlock", "menu", "display_on"])

    def test_display_burst_never_evicts_user_events(self):
        # the queue holds 64 entries: a monitor-change storm must not push out select/menu/activate/endsession
        host = win32.HostWindow(lambda e: None, lambda: None)
        host._emit("select", 1, 1)
        host._emit("activate")
        host._emit("menu", 2, 2)
        for i in range(500):
            host._emit("display", i, i)
            host._emit("workarea")
            host._emit("theme")
            host._emit("tray", i % 2)
        host._emit("endsession")
        q = [tuple(e) for e in queued(host)]
        self.assertEqual(q[:3], [("select", 1, 1), ("activate", 0, 0), ("menu", 2, 2)])
        self.assertEqual(q[-1], ("endsession", 0, 0))
        self.assertEqual(sorted(q[3:-1]), [("display", 499, 499), ("theme", 0, 0), ("tray", 1, 0), ("workarea", 0, 0)])

    def test_events_reach_pump_thread_and_coalesce(self):
        # SendMessage for every synthetic event: sent messages are dispatched before posted ones, so mixing the
        # two made the order depend on timing. Payloads are sizes no real display reports.
        send = ctypes.WinDLL("user32").SendMessageW
        send.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        send.restype = ctypes.c_ssize_t
        rec = Recorder()
        host = win32.HostWindow(rec.on_event, rec.wake, class_name="DeskCat.TestHost")
        self.assertTrue(host.start())
        try:
            self.assertTrue(host.post(win32.WM_APP_ACTIVATE))
            self.assertTrue(rec.woken.wait(2))
            self.assertNotEqual(rec.wake_threads[0], threading.get_ident())      # wake ran on the host thread
            send(host.hwnd, win32.WM_DISPLAYCHANGE, 32, 567 << 16 | 1234)
            send(host.hwnd, win32.WM_SETTINGCHANGE, win32.SPI_SETWORKAREA, 0)
            send(host.hwnd, win32.WM_DISPLAYCHANGE, 32, 678 << 16 | 2345)
            theme = ctypes.create_unicode_buffer("ImmersiveColorSet")
            send(host.hwnd, win32.WM_SETTINGCHANGE, 0, ctypes.addressof(theme))
            self.assertTrue(wait_for(lambda: any(e.kind == "activate" for e in queued(host))))
            host.pump()
            ev = [tuple(e) for e in rec.events]
            self.assertEqual([tuple(e) for e in own(rec.events)], [("activate", 0, 0)])
            self.assertNotIn(("display", 1234, 567), ev)                          # superseded payload dropped
            displays = [e for e in ev if e[0] == "display"]
            self.assertEqual(len(displays), 1)                                    # one pending display event
            real = {(m.rect[2] - m.rect[0], m.rect[3] - m.rect[1]) for m in win32.monitor_rects()}
            self.assertTrue(displays[0] == ("display", 2345, 678) or displays[0][1:] in real, displays)
            self.assertEqual(sum(e[0] == "workarea" for e in ev), 1)
            self.assertEqual(sum(e[0] == "theme" for e in ev), 1)
            self.assertEqual(set(rec.threads), {threading.get_ident()})
        finally:
            host.stop()
        self.assertFalse(host.running)
        self.assertNotIn(host.hwnd, win32._HOSTS)

    def test_lock_unlock_and_display_power_messages(self):
        send = ctypes.WinDLL("user32").SendMessageW
        send.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        send.restype = ctypes.c_ssize_t
        rec = Recorder()
        host = win32.DisplayWatcher(rec.on_event, rec.wake)
        self.assertTrue(host.start())
        try:
            self.assertEqual(host.notifications, (True, True))                     # WTS + power registered
            wait_for(lambda: any(e.kind.startswith("display_") for e in queued(host)), 0.5)  # real initial state
            host.pump()
            rec.events.clear()

            def power(state, setting=win32.GUID_CONSOLE_DISPLAY_STATE):
                pbs = win32.POWERBROADCAST_SETTING(PowerSetting=setting, DataLength=4)
                pbs.Data[0] = state
                return send(host.hwnd, win32.WM_POWERBROADCAST, win32.PBT_POWERSETTINGCHANGE, ctypes.addressof(pbs))

            def drain():
                host.pump()
                out = [e.kind for e in rec.events]
                rec.events.clear()
                return out

            send(host.hwnd, win32.WM_WTSSESSION_CHANGE, win32.WTS_SESSION_LOCK, 1)
            self.assertEqual(drain(), ["lock"])
            send(host.hwnd, win32.WM_WTSSESSION_CHANGE, win32.WTS_SESSION_UNLOCK, 1)
            self.assertEqual(drain(), ["unlock"])
            send(host.hwnd, win32.WM_WTSSESSION_CHANGE, 0x5, 1)                   # WTS_SESSION_LOGON: ignored
            self.assertEqual(drain(), [])
            self.assertEqual(power(0), 1)                                         # TRUE returned
            self.assertEqual(drain(), ["display_off"])
            power(1)
            self.assertEqual(drain(), ["display_on"])
            power(2)                                                              # dimmed counts as on
            self.assertEqual(drain(), ["display_on"])
            power(0, setting=win32.guid("{02731015-4510-4526-99E6-E5A17EBD1AEA}"))  # another setting: ignored
            self.assertEqual(drain(), [])
            send(host.hwnd, win32.WM_WTSSESSION_CHANGE, win32.WTS_SESSION_LOCK, 1)  # lock then unlock, one pump
            send(host.hwnd, win32.WM_WTSSESSION_CHANGE, win32.WTS_SESSION_UNLOCK, 1)
            self.assertEqual(drain(), ["unlock"])
        finally:
            host.stop()
        self.assertEqual(host.notifications, (False, False))                     # unregistered on destroy

    def test_wake_error_is_retried(self):
        calls = []

        def bad_wake():
            calls.append(1)
            raise RuntimeError("main thread is not in main loop")

        host = win32.HostWindow(lambda e: None, bad_wake, class_name="DeskCat.TestHost")
        self.assertTrue(host.start())
        try:
            host.post(win32.WM_APP_ACTIVATE)
            host.post(win32.WM_APP_ACTIVATE)
            self.assertTrue(wait_for(lambda: len(calls) >= 2))   # >=: real broadcasts may add wakes
        finally:
            host.stop()

    def test_start_stop_cycles_leave_no_threads(self):
        before = threading.active_count()
        for _ in range(30):
            host = win32.HostWindow(lambda e: None, lambda: None, class_name="DeskCat.TestHost")
            self.assertTrue(host.start())
            host.stop()
        self.assertTrue(wait_for(lambda: threading.active_count() == before))
        self.assertEqual(win32._HOSTS, {})

    def test_signal_running_instance(self):
        rec = Recorder()
        host = win32.HostWindow(rec.on_event, rec.wake, class_name="DeskCat.TestSignal")
        self.assertTrue(host.start())
        try:
            self.assertTrue(win32.signal_running_instance(("DeskCat.NoSuchClass", "DeskCat.TestSignal")))
            self.assertTrue(wait_for(lambda: any(e.kind == "activate" for e in queued(host))))  # not just any wake
            host.pump()
            self.assertEqual([e.kind for e in own(rec.events)], ["activate"])
        finally:
            host.stop()
        self.assertFalse(win32.signal_running_instance(("DeskCat.NoSuchClass",)))

    def test_cross_thread_wake_into_real_tk(self):
        root = tk.Tk()
        root.withdraw()
        rec = Recorder()
        host = win32.HostWindow(rec.on_event, lambda: root.after(0, host.pump), class_name="DeskCat.TestHost")
        self.assertTrue(host.start())
        t0 = []

        def go():
            t0.append(time.perf_counter())
            host.post(win32.WM_APP_ACTIVATE)

        def check():
            if own(rec.events) or time.perf_counter() - t0[0] > 2:
                root.quit()
            else:
                root.after(1, check)

        root.after(50, go)
        root.after(60, check)
        root.mainloop()
        lat = (time.perf_counter() - t0[0]) * 1000
        host.stop()
        root.destroy()
        self.assertEqual([e.kind for e in own(rec.events)], ["activate"])
        self.assertEqual(set(rec.threads), {threading.get_ident()})            # on_event ran on the Tk thread
        print("\n  cross-thread wake into mainloop: event handled within %.1f ms" % lat, file=sys.stderr)


class TestTrayHost(unittest.TestCase):
    def setUp(self):
        self.real_shell = win32.shell32
        self.shell = win32.shell32 = FakeShell()

    def tearDown(self):
        win32.shell32 = self.real_shell

    def start_tray(self):
        rec = Recorder()
        tray = win32.TrayHost(rec.on_event, rec.wake, class_name="DeskCat.TestTray")
        self.assertTrue(tray.start(icon_image(), "Desk Cat test"))
        return tray, rec

    def test_add_version_callbacks_and_delete(self):
        tray, rec = self.start_tray()
        try:
            add, ver = self.shell.calls[:2]
            self.assertEqual((add["op"], add["cb"], add["uid"], add["msg"], add["tip"]),
                             (win32.NIM_ADD, 976 if X64 else add["cb"], 1, win32.WM_APP_TRAY, "Desk Cat test"))
            self.assertEqual(add["flags"], win32.NIF_MESSAGE | win32.NIF_ICON | win32.NIF_TIP | win32.NIF_SHOWTIP)
            self.assertTrue(add["icon"])
            self.assertEqual(add["hwnd"], tray.hwnd)
            self.assertEqual((ver["op"], ver["ver"]), (win32.NIM_SETVERSION, 4))
            self.assertTrue(tray.visible)
            packed = ((50 & 0xFFFF) << 16) | (-100 & 0xFFFF)                     # anchor x=-100 (left monitor), y=50
            tray.post(win32.WM_APP_TRAY, packed, (1 << 16) | win32.NIN_SELECT)
            tray.post(win32.WM_APP_TRAY, packed, (1 << 16) | win32.NIN_KEYSELECT)   # duplicate within 0.3 s
            tray.post(win32.WM_APP_TRAY, packed, (1 << 16) | win32.WM_CONTEXTMENU)
            self.assertTrue(wait_for(lambda: any(e.kind == "menu" for e in queued(tray))))
            tray.pump()
            self.assertEqual([(e.kind, e.x, e.y) for e in own(rec.events)],
                             [("tray", 1, 0), ("select", -100, 50), ("menu", -100, 50)])
        finally:
            tray.stop()
        self.assertEqual(self.shell.ops()[-1], win32.NIM_DELETE)
        self.assertFalse(tray.visible)
        self.assertFalse(tray.running)

    def test_tray_also_registers_session_and_power(self):
        tray, rec = self.start_tray()
        try:
            self.assertEqual(tray.notifications, (True, True))
        finally:
            tray.stop()
        self.assertEqual(tray.notifications, (False, False))

    def test_notify_with_large_icon(self):
        tray, rec = self.start_tray()
        try:
            self.assertTrue(tray.notify("Desk Cat 1.1 is ready", "Click to install", icon_image(64, 255, 90)))
            self.assertTrue(wait_for(lambda: self.shell.calls[-1]["flags"] == win32.NIF_INFO))
            c = self.shell.calls[-1]
            self.assertEqual((c["op"], c["info_title"], c["info"]),
                             (win32.NIM_MODIFY, "Desk Cat 1.1 is ready", "Click to install"))
            self.assertEqual(c["info_flags"], win32.NIIF_USER | win32.NIIF_LARGE_ICON | win32.NIIF_RESPECT_QUIET_TIME)
            self.assertTrue(c["balloon_icon"])
            self.assertEqual(c["icon"], tray._hicon)                               # tray icon unchanged
        finally:
            tray.stop()
        self.assertIsNone(tray._balloon_icon)                                    # destroyed with the host

    def test_notify_without_icon_and_truncation(self):
        tray, rec = self.start_tray()
        try:
            self.assertTrue(tray.notify("T" * 100, "x" * 400))
            self.assertTrue(wait_for(lambda: self.shell.calls[-1]["flags"] == win32.NIF_INFO))
            c = self.shell.calls[-1]
            self.assertEqual(c["info_flags"], win32.NIIF_INFO | win32.NIIF_RESPECT_QUIET_TIME)
            self.assertFalse(c["balloon_icon"])
            self.assertEqual((len(c["info_title"]), len(c["info"])), (63, 255))
        finally:
            tray.stop()
        self.assertFalse(tray.notify("after stop", "no host"))

    def test_notify_needs_the_icon_in_the_tray(self):
        self.shell.result = False                                                 # shell not ready: icon not added
        tray, rec = self.start_tray()
        try:
            n = len(self.shell.calls)
            self.assertFalse(tray.notify("t", "x"))
            time.sleep(0.05)
            self.assertEqual(len(self.shell.calls), n)
        finally:
            tray.stop()

    def test_balloon_click_event_and_timeout_ignored(self):
        tray, rec = self.start_tray()
        try:
            for ev in (win32.NIN_BALLOONSHOW, win32.NIN_BALLOONTIMEOUT, win32.NIN_BALLOONHIDE,
                       win32.NIN_BALLOONUSERCLICK):
                tray.post(win32.WM_APP_TRAY, 0, (1 << 16) | ev)
            self.assertTrue(wait_for(lambda: any(e.kind == "balloon_click" for e in queued(tray))))
            time.sleep(0.05)
            tray.pump()
            self.assertEqual([e.kind for e in own(rec.events)], ["tray", "balloon_click"])
        finally:
            tray.stop()

    def test_taskbar_created_readds(self):
        tray, rec = self.start_tray()
        try:
            n = len(self.shell.calls)
            tray.post(tray._taskbar_msg)
            self.assertTrue(wait_for(lambda: len(self.shell.calls) >= n + 2))
            self.assertEqual(self.shell.ops()[n:n + 2], [win32.NIM_ADD, win32.NIM_SETVERSION])
        finally:
            tray.stop()

    def test_shell_not_ready_then_retry(self):
        self.shell.result = False
        tray, rec = self.start_tray()
        try:
            self.assertFalse(tray.visible)
            self.assertEqual(self.shell.ops(), [win32.NIM_ADD, win32.NIM_MODIFY])
            self.shell.result = True
            tray.post(win32.WM_TIMER, win32.RETRY_TIMER)                          # what the 2 s timer sends
            self.assertTrue(wait_for(lambda: tray.visible))
            tray.pump()
            self.assertEqual([e.kind for e in own(rec.events)], ["tray"])
        finally:
            tray.stop()

    def test_set_icon_and_tip(self):
        tray, rec = self.start_tray()
        try:
            first = tray._hicon
            self.assertTrue(tray.set_icon(icon_image(20, 255, 50)))
            self.assertTrue(wait_for(lambda: tray._hicon != first))
            self.assertTrue(tray.set_tip("Desk Cat (paused)"))
            self.assertTrue(wait_for(lambda: self.shell.calls[-1]["tip"] == "Desk Cat (paused)"))
            mods = [c for c in self.shell.calls if c["op"] == win32.NIM_MODIFY]
            self.assertEqual([c["flags"] for c in mods], [win32.NIF_ICON, win32.NIF_TIP | win32.NIF_SHOWTIP])
            self.assertEqual(mods[0]["icon"], tray._hicon)
        finally:
            tray.stop()
        self.assertIsNone(tray._hicon)
        self.assertFalse(tray.set_icon(icon_image()))                            # host gone: icon not leaked

    def test_wndproc_exception_is_contained(self):
        tray, rec = self.start_tray()
        try:
            def boom(*a):
                raise RuntimeError("x")
            tray._emit = boom
            tray.post(win32.WM_APP_TRAY, 0, win32.NIN_SELECT)
            tray.post(win32.WM_APP_TRAY, 0, win32.NIN_SELECT)
            time.sleep(0.05)
            self.assertTrue(tray.running)
        finally:
            del tray._emit
            tray.stop()


class StubUser32:
    """Records calls that would change the desktop (minimize, foreground) instead of making them."""

    def __init__(self, real):
        self.real, self.calls = real, []

    def ShowWindow(self, hwnd, cmd):
        self.calls.append(("ShowWindow", hwnd, cmd))
        return True

    def SetForegroundWindow(self, hwnd):
        self.calls.append(("SetForegroundWindow", hwnd))
        return True

    def __getattr__(self, name):
        return getattr(self.real, name)


class TestUiHelpers(unittest.TestCase):
    """deskcat.win32 helpers used by the UI (names/semantics of staging/ui/_win32_shim.py)."""

    def setUp(self):
        self.host = win32.HostWindow(lambda e: None, lambda: None, class_name="DeskCat.TestUi")  # hidden window
        self.assertTrue(self.host.start())
        self.addCleanup(self.host.stop)

    def test_hwnd_of_tk_root(self):
        root = tk.Tk()
        root.withdraw()
        try:
            root.update_idletasks()
            h = win32.hwnd_of(root)
            self.assertTrue(h)
            self.assertEqual(h, win32.user32.GetParent(root.winfo_id()) or root.winfo_id())
            self.assertNotEqual(h, root.winfo_id())                             # the wrapper, not the child
        finally:
            root.destroy()

    def test_set_ex_style(self):
        h = self.host.hwnd
        before = win32.user32.GetWindowLongPtrW(h, win32.GWL_EXSTYLE)
        self.assertTrue(before & win32.WS_EX_TOOLWINDOW)
        self.assertIsNone(win32.set_ex_style(h, add=win32.WS_EX_LAYERED, remove=win32.WS_EX_TOOLWINDOW))
        after = win32.user32.GetWindowLongPtrW(h, win32.GWL_EXSTYLE)
        self.assertEqual(after & (win32.WS_EX_LAYERED | win32.WS_EX_TOOLWINDOW), win32.WS_EX_LAYERED)
        win32.set_ex_style(h, win32.WS_EX_TOOLWINDOW, win32.WS_EX_LAYERED)       # positional form
        self.assertEqual(win32.user32.GetWindowLongPtrW(h, win32.GWL_EXSTYLE), before)

    def test_round_corners(self):
        ok = win32.round_corners(self.host.hwnd)
        self.assertIsInstance(ok, bool)
        if sys.getwindowsversion().build >= 22000:                              # Windows 11
            self.assertTrue(ok)
        self.assertFalse(win32.round_corners(None))                             # no window: failure, no raise

    def test_minimize_and_foreground_call_the_right_api(self):
        real = win32._user32x
        stub = win32._user32x = StubUser32(real)
        try:
            win32.minimize(1234)
            win32.foreground(5678)
        finally:
            win32._user32x = real
        self.assertEqual(stub.calls, [("ShowWindow", 1234, 6), ("SetForegroundWindow", 5678)])

    def test_show_window_round_trip(self):
        # the host window is 0x0 px at (0, 0): showing it draws nothing, and SW_SHOWNOACTIVATE takes no focus
        h = self.host.hwnd
        fg = win32.foreground_window()
        self.assertFalse(win32._user32x.IsWindowVisible(h))
        self.assertTrue(win32.show_window(h, False))                             # already hidden: still True
        self.assertTrue(win32.show_window(h, True))
        self.assertTrue(win32._user32x.IsWindowVisible(h))
        self.assertEqual(win32.foreground_window(), fg)                         # not activated
        self.assertTrue(win32.show_window(h, False))
        self.assertFalse(win32._user32x.IsWindowVisible(h))
        self.assertFalse(win32.show_window(None, True))                         # no window: False, no raise

    def test_show_window_commands(self):
        real = win32._user32x
        stub = win32._user32x = StubUser32(real)
        try:
            win32.show_window(1234, True)
            win32.show_window(1234, False)
        finally:
            win32._user32x = real
        self.assertEqual(stub.calls, [("ShowWindow", 1234, 4), ("ShowWindow", 1234, 0)])

    def test_foreground_window_read_only(self):
        h = win32.foreground_window()
        self.assertTrue(h is None or isinstance(h, int))

    def test_monitor_at_and_dpi_of(self):
        mons = win32.monitor_rects()
        prim = next(m for m in mons if m.primary)
        cx, cy = (prim.rect[0] + prim.rect[2]) // 2, (prim.rect[1] + prim.rect[3]) // 2
        work, dpi = win32.monitor_at(cx, cy)
        self.assertEqual((work, dpi), (prim.work, prim.dpi))
        self.assertEqual(work, win32.work_area())
        far_work, far_dpi = win32.monitor_at(-10 ** 6, 10 ** 6)                  # nearest monitor
        self.assertIn((far_work, far_dpi), [(m.work, m.dpi) for m in mons])
        self.assertEqual(win32.dpi_of(self.host.hwnd), win32.monitor_at(0, 0)[1])  # hidden window sits at (0, 0)
        self.assertEqual(win32.dpi_of(None), win32._system_dpi())               # unknown window: system DPI
        print("\n  monitor_at(primary centre) = %s, dpi_of(host) = %d" % ((work, dpi), win32.dpi_of(self.host.hwnd)),
              file=sys.stderr)

    def test_layered_close_is_idempotent(self):
        lw = win32.LayeredWindow(None)
        lw._alloc(10, 10)
        lw.close()
        lw.close()
        self.assertEqual((lw.mem, lw.bmp, lw.screen, lw.size), (None, None, None, None))

    def test_shim_names_exist(self):
        for n in ("hwnd_of", "set_ex_style", "round_corners", "minimize", "foreground", "foreground_window",
                  "monitor_at", "dpi_of", "LayeredWindow", "GWL_EXSTYLE", "WS_EX_LAYERED", "WS_EX_TOOLWINDOW",
                  "WS_EX_TOPMOST", "WS_EX_APPWINDOW", "SW_MINIMIZE", "show_window", "SW_HIDE", "SW_SHOWNOACTIVATE", "DWMWA_WINDOW_CORNER_PREFERENCE",
                  "DWMWCP_ROUND", "MONITORINFO", "BLENDFUNCTION", "BITMAPINFOHEADER", "user32", "gdi32",
                  "dwmapi", "shcore"):
            self.assertTrue(hasattr(win32, n), n)
        self.assertEqual((win32.SW_MINIMIZE, win32.DWMWA_WINDOW_CORNER_PREFERENCE, win32.DWMWCP_ROUND), (6, 33, 2))


class TestWindowAppId(unittest.TestCase):
    """Per-window taskbar identity, on a hidden (never shown) host window."""

    def setUp(self):
        self.host = win32.DisplayWatcher(lambda e: None, lambda: None, class_name="DeskCat.TestAppId")
        self.assertTrue(self.host.start())
        self.addCleanup(self.host.stop)
        self.ico = paths.resource_path(os.path.join("assets", "desk_cat.ico"))

    def test_round_trip(self):
        h = self.host.hwnd
        self.assertEqual(win32.window_app_props(h), dict(id=None, relaunch_command=None, icon=None, display_name=None))
        cmd = startup.relaunch_command()
        self.assertTrue(win32.set_window_app_id(h, icon_path=self.ico, relaunch_command=cmd))
        props = win32.window_app_props(h)
        self.assertEqual(props, dict(id=win32.APP_USER_MODEL_ID, relaunch_command=cmd,
                                     icon=os.path.abspath(self.ico) + ",0", display_name="Desk Cat"))
        big, small = win32._window_icons[h]
        self.assertEqual(win32._user32x.SendMessageW(h, win32.WM_GETICON, win32.ICON_BIG, 0), big)
        self.assertEqual(win32._user32x.SendMessageW(h, win32.WM_GETICON, win32.ICON_SMALL, 0), small)
        self.assertTrue(win32.set_window_app_id(h, "al-nezad.DeskCat.Other", icon_path=self.ico))   # replace
        self.assertEqual(win32.window_app_props(h)["id"], "al-nezad.DeskCat.Other")
        self.assertNotEqual(win32._window_icons[h], (big, small))
        self.assertTrue(win32.clear_window_app_id(h))
        self.assertEqual(win32.window_app_props(h), dict(id=None, relaunch_command=None, icon=None, display_name=None))

    def test_minimal_and_failures(self):
        h = self.host.hwnd
        self.assertTrue(win32.set_window_app_id(h, display_name=None))            # AUMID only, no icon
        self.assertEqual(win32.window_app_props(h)["id"], win32.APP_USER_MODEL_ID)
        self.assertIsNone(win32.window_app_props(h)["icon"])
        self.assertFalse(win32.set_window_icon(h, os.path.join(TMP_MISSING, "nope.ico")))
        self.assertFalse(win32.set_window_app_id(None))                           # no window: False, no raise
        self.assertIsNone(win32.window_app_props(None))
        win32.clear_window_app_id(h)

    @unittest.skipUnless(X64, "sizes are for 64-bit Python")
    def test_struct_sizes(self):
        self.assertEqual(ctypes.sizeof(win32.PROPVARIANT), 24)
        self.assertEqual(ctypes.sizeof(win32.PROPERTYKEY), 20)


class TestSingleInstance(unittest.TestCase):
    def test_mutex(self):
        name = "DeskCat.TestMutex.%d" % os.getpid()
        self.assertTrue(win32.acquire_single_instance(name))
        self.assertFalse(win32.acquire_single_instance(name))


if __name__ == "__main__":
    unittest.main(verbosity=2)
