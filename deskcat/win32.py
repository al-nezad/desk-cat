"""Win32 layer for Desk Cat: ctypes declarations, layered windows, monitors, the hidden host window and the
notification-area (tray) icon. Standard library only (Pillow images are duck-typed, never imported).

Thread rules (Phase 2 decision 5):
- Nothing in a WNDPROC ever calls tkinter. `HostWindow`/`TrayHost` run their window and `GetMessageW` loop on
  their OWN thread. Events go into a deque; the host then calls `wake()`, the shared coalesced Waker that does
  a cross-thread `root.after(0, kick)`. The Tk thread calls `host.pump()`, which runs `on_event(ev)` there.
- Tk-thread methods (`set_icon`, `set_tip`, `stop`, `pump`) only post messages or touch the deque; they
  never block on the host thread, except `stop()`'s bounded `join(timeout)`.

Declarations live on private `WinDLL` objects, so they never change the process-global `ctypes.windll.*` that
the bench tools also use. Call through the module attribute (`win32.user32.X`) so tests can patch one place.
- `user32`, `gdi32`, `winmm`: the per-frame/per-poll handles, declared exactly as in v1.0.2 (same argtypes, and
  none on GetAsyncKeyState/GetCursorPos/GetLastInputInfo/GetSystemMetrics/SystemParametersInfoW). Measured on
  the 248-key scan: windll 153 us, private WinDLL 152 us, +argtypes 175 us, +use_last_error 167 us, both 192 us.
- `_user32x`, `_gdi32x`, `kernel32`, `shell32`: `use_last_error=True`, for rare calls whose error code we read.
  `kernel32.GetLastError()` still works for the entry's mutex check (it sees the saved value, verified: 183).
"""
import collections
import ctypes
import ctypes.wintypes as wt
import os
import sys
import threading
import time
import uuid
import winreg

# ------------------------------------------------------------------ DPI (unchanged behaviour: PMv1 at import)
DPI_HRESULT = None                      # diagnostic only: 0 = S_OK, 0x80070005 = awareness was already set
try:
    DPI_HRESULT = ctypes.windll.shcore.SetProcessDpiAwareness(2) & 0xFFFFFFFF
except Exception:
    ctypes.windll.user32.SetProcessDPIAware()

# ------------------------------------------------------------------ libraries and types
user32 = ctypes.WinDLL("user32")                       # hot paths: declarations exactly as v1.0.2
gdi32 = ctypes.WinDLL("gdi32")
_user32x = ctypes.WinDLL("user32", use_last_error=True)  # host window, tray, monitors, icons
_gdi32x = ctypes.WinDLL("gdi32", use_last_error=True)    # DIB/bitmap creation (error code reported)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
winmm = ctypes.WinDLL("winmm")
try:
    shcore = ctypes.WinDLL("shcore")
except OSError:                         # Windows 7/8.0
    shcore = None
try:
    dwmapi = ctypes.WinDLL("dwmapi")
except OSError:
    dwmapi = None
try:
    wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
except OSError:
    wtsapi32 = None
ole32 = ctypes.WinDLL("ole32")

VP = ctypes.c_void_p
LRESULT = ctypes.c_ssize_t
UINT_PTR = ctypes.c_size_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, VP, VP, ctypes.POINTER(wt.RECT), wt.LPARAM)


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hwndActive", VP), ("hwndFocus", VP),
                ("hwndCapture", VP), ("hwndMenuOwner", VP), ("hwndMoveSize", VP), ("hwndCaret", VP),
                ("rcCaret", wt.RECT)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):             # full Vista+ layout: 976 bytes on x64
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT),
                ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
                ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD), ("szInfo", wt.WCHAR * 256),
                ("uVersion", wt.UINT),                # union with uTimeout
                ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD), ("guidItem", GUID),
                ("hBalloonIcon", wt.HICON)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wt.BOOL), ("xHotspot", wt.DWORD), ("yHotspot", wt.DWORD),
                ("hbmMask", wt.HBITMAP), ("hbmColor", wt.HBITMAP)]


MSG = wt.MSG


def _decl(dll, name, restype, *argtypes):
    f = getattr(dll, name)
    f.restype, f.argtypes = restype, list(argtypes)
    return f


# v1.0.2 declarations (desk_cat.pyw 52-70, 91-94), unchanged: same functions, same argtypes/restype, nothing
# added to the per-poll calls (GetAsyncKeyState, GetCursorPos, GetLastInputInfo, GetSystemMetrics, timer)
user32.GetDC.restype = VP
user32.GetDC.argtypes = [VP]
user32.GetParent.restype = VP
user32.GetParent.argtypes = [VP]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [VP, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [VP, ctypes.c_int, ctypes.c_ssize_t]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetClassNameW.argtypes = [VP, ctypes.c_wchar_p, ctypes.c_int]
user32.SetWindowPos.argtypes = [VP, VP, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
user32.UpdateLayeredWindow.argtypes = [VP, VP, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE), VP,
                                       ctypes.POINTER(wt.POINT), wt.DWORD, ctypes.POINTER(BLENDFUNCTION),
                                       wt.DWORD]
user32.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.POINTER(GUITHREADINFO)]
gdi32.CreateCompatibleDC.restype = VP
gdi32.CreateCompatibleDC.argtypes = [VP]
gdi32.CreateDIBSection.restype = VP
gdi32.CreateDIBSection.argtypes = [VP, VP, ctypes.c_uint, ctypes.POINTER(VP), VP, wt.DWORD]
gdi32.SelectObject.restype = VP
gdi32.SelectObject.argtypes = [VP, VP]
gdi32.DeleteObject.argtypes = [VP]
kernel32.CreateMutexW.restype = VP
# new, off the hot path
_decl(user32, "ReleaseDC", ctypes.c_int, VP, VP)
_decl(gdi32, "DeleteDC", wt.BOOL, VP)
_decl(_gdi32x, "CreateDIBSection", VP, VP, VP, ctypes.c_uint, ctypes.POINTER(VP), VP, wt.DWORD)
_decl(_gdi32x, "CreateBitmap", VP, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, VP)
_decl(_gdi32x, "DeleteObject", wt.BOOL, VP)
_decl(kernel32, "CloseHandle", wt.BOOL, VP)
_decl(kernel32, "GetModuleHandleW", wt.HMODULE, wt.LPCWSTR)
# monitors
_decl(_user32x, "EnumDisplayMonitors", wt.BOOL, VP, VP, MONITORENUMPROC, wt.LPARAM)
_decl(_user32x, "GetMonitorInfoW", wt.BOOL, VP, ctypes.POINTER(MONITORINFO))
_decl(_user32x, "MonitorFromPoint", VP, wt.POINT, wt.DWORD)
if shcore is not None:
    _decl(shcore, "GetDpiForMonitor", ctypes.c_long, VP, ctypes.c_int, ctypes.POINTER(wt.UINT),
          ctypes.POINTER(wt.UINT))
# host window and tray
_decl(_user32x, "RegisterClassW", wt.ATOM, ctypes.POINTER(WNDCLASSW))
_decl(_user32x, "CreateWindowExW", wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
      ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID)
_decl(_user32x, "DestroyWindow", wt.BOOL, wt.HWND)
_decl(_user32x, "DefWindowProcW", LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_decl(_user32x, "GetMessageW", wt.BOOL, ctypes.POINTER(MSG), wt.HWND, wt.UINT, wt.UINT)
_decl(_user32x, "TranslateMessage", wt.BOOL, ctypes.POINTER(MSG))
_decl(_user32x, "DispatchMessageW", LRESULT, ctypes.POINTER(MSG))
_decl(_user32x, "PostMessageW", wt.BOOL, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_decl(_user32x, "PostQuitMessage", None, ctypes.c_int)
_decl(_user32x, "RegisterWindowMessageW", wt.UINT, wt.LPCWSTR)
_decl(_user32x, "SetTimer", UINT_PTR, wt.HWND, UINT_PTR, wt.UINT, VP)
_decl(_user32x, "KillTimer", wt.BOOL, wt.HWND, UINT_PTR)
_decl(_user32x, "FindWindowW", wt.HWND, wt.LPCWSTR, wt.LPCWSTR)
_decl(_user32x, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))
_decl(_user32x, "AllowSetForegroundWindow", wt.BOOL, wt.DWORD)
_decl(_user32x, "CreateIconIndirect", wt.HICON, ctypes.POINTER(ICONINFO))
_decl(_user32x, "DestroyIcon", wt.BOOL, wt.HICON)
_decl(shell32, "Shell_NotifyIconW", wt.BOOL, wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
_decl(shell32, "SetCurrentProcessExplicitAppUserModelID", ctypes.c_long, wt.LPCWSTR)
_decl(shell32, "SHGetKnownFolderPath", ctypes.c_long, ctypes.POINTER(GUID), wt.DWORD, VP, ctypes.POINTER(VP))
_decl(ole32, "CoTaskMemFree", None, VP)
_decl(ole32, "CoInitializeEx", ctypes.c_long, VP, wt.DWORD)
_decl(ole32, "CoUninitialize", None)
_decl(shell32, "SHGetPropertyStoreForWindow", ctypes.c_long, wt.HWND, ctypes.POINTER(GUID), ctypes.POINTER(VP))
_decl(_user32x, "LoadImageW", VP, VP, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT)
_decl(_user32x, "SendMessageW", LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
# session lock / display power notifications for the host window
_decl(_user32x, "RegisterPowerSettingNotification", VP, VP, ctypes.POINTER(GUID), wt.DWORD)
_decl(_user32x, "UnregisterPowerSettingNotification", wt.BOOL, VP)
if wtsapi32 is not None:
    _decl(wtsapi32, "WTSRegisterSessionNotification", wt.BOOL, wt.HWND, wt.DWORD)
    _decl(wtsapi32, "WTSUnRegisterSessionNotification", wt.BOOL, wt.HWND)
# settings window / popup helpers (UI)
_decl(_user32x, "ShowWindow", wt.BOOL, VP, ctypes.c_int)
_decl(_user32x, "IsWindowVisible", wt.BOOL, VP)
_decl(_user32x, "SetForegroundWindow", wt.BOOL, VP)
_decl(_user32x, "GetForegroundWindow", VP)
if dwmapi is not None:
    _decl(dwmapi, "DwmSetWindowAttribute", ctypes.c_long, VP, wt.DWORD, VP, wt.DWORD)
for _name, _res, _args in (("GetSystemMetricsForDpi", ctypes.c_int, (ctypes.c_int, wt.UINT)),   # Windows 10 1607+
                           ("GetDpiForWindow", wt.UINT, (VP,)),
                           ("GetDpiForSystem", wt.UINT, ())):
    try:
        _decl(_user32x, _name, _res, *_args)
    except AttributeError:
        pass
del _name, _res, _args

# ------------------------------------------------------------------ constants
GWL_EXSTYLE, GWL_STYLE = -20, -16
WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_APPWINDOW = 0x80000, 0x80, 0x8, 0x40000
WS_EX_TRANSPARENT, WS_EX_NOACTIVATE = 0x20, 0x08000000
WS_POPUP = 0x80000000
ES_PASSWORD = 0x20
HWND_TOPMOST = VP(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
ULW_ALPHA = 2
ERROR_ALREADY_EXISTS, ERROR_CLASS_ALREADY_EXISTS = 183, 1410
MONITOR_DEFAULTTOPRIMARY, MONITOR_DEFAULTTONEAREST = 1, 2
SM_CXSMICON = 49
SW_HIDE, SW_SHOWNOACTIVATE, SW_MINIMIZE = 0, 4, 6
DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND = 33, 2
SPI_GETWORKAREA, SPI_SETWORKAREA = 0x30, 0x2F
WM_DESTROY, WM_CLOSE, WM_SETTINGCHANGE, WM_ENDSESSION = 0x0002, 0x0010, 0x001A, 0x0016
WM_DISPLAYCHANGE, WM_CONTEXTMENU, WM_TIMER, WM_APP = 0x007E, 0x007B, 0x0113, 0x8000
NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_SETVERSION = 0, 1, 2, 4
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_SHOWTIP = 0x1, 0x2, 0x4, 0x80
NOTIFYICON_VERSION_4 = 4
NIN_SELECT, NIN_KEYSELECT = 0x400, 0x401
NIN_BALLOONSHOW, NIN_BALLOONHIDE, NIN_BALLOONTIMEOUT, NIN_BALLOONUSERCLICK = 0x402, 0x403, 0x404, 0x405
NIF_INFO = 0x10
NIIF_INFO, NIIF_USER, NIIF_LARGE_ICON, NIIF_RESPECT_QUIET_TIME = 0x1, 0x4, 0x20, 0x80
SM_CXICON = 11
WM_SETICON, WM_GETICON, ICON_SMALL, ICON_BIG = 0x0080, 0x007F, 0, 1
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
VT_EMPTY, VT_LPWSTR = 0, 31
COINIT_APARTMENTTHREADED = 0x2
WM_APP_TRAY = WM_APP + 1               # tray callback message
WM_APP_ACTIVATE = WM_APP + 2           # posted by a second instance (signal_running_instance)
WM_APP_SET_ICON = WM_APP + 3           # wParam = new HICON (ownership passes to the host thread)
WM_APP_SET_TIP = WM_APP + 4
WM_APP_NOTIFY = WM_APP + 5             # wParam = balloon HICON or 0 (ownership passes to the host thread)
HOST_CLASS = "DeskCat.Host"            # display watcher without a tray icon
TRAY_CLASS = "DeskCat.TrayHost"
RETRY_TIMER = 1                        # NIM_ADD retry while the shell is not ready (autostart)
SESSION_RETRY_TIMER = 2                # WTSRegisterSessionNotification retry (session service not ready at logon)
WM_WTSSESSION_CHANGE, WTS_SESSION_LOCK, WTS_SESSION_UNLOCK, NOTIFY_FOR_THIS_SESSION = 0x02B1, 0x7, 0x8, 0
WM_POWERBROADCAST, PBT_POWERSETTINGCHANGE, DEVICE_NOTIFY_WINDOW_HANDLE = 0x0218, 0x8013, 0


def guid(text):
    """GUID structure from its string form, e.g. guid("{6FE69556-704A-47A0-8F24-C28D936FDA47}")."""
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


GUID_CONSOLE_DISPLAY_STATE = guid("{6FE69556-704A-47A0-8F24-C28D936FDA47}")   # data: 0 off, 1 on, 2 dimmed
FOLDERID_Startup = guid("{B97D20BB-F46A-4C97-BA10-5E3608430854}")
FOLDERID_RoamingAppData = guid("{3EB685DB-65F9-4CF6-A03A-E3EF65729F3D}")


class POWERBROADCAST_SETTING(ctypes.Structure):
    _fields_ = [("PowerSetting", GUID), ("DataLength", wt.DWORD), ("Data", ctypes.c_ubyte * 4)]


def known_folder(folder_id):
    """Path of a shell known folder (SHGetKnownFolderPath), or None if it cannot be resolved."""
    p = VP()
    try:
        hr = shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(p))
        return ctypes.wstring_at(p.value) if hr == 0 and p.value else None
    except OSError:
        return None
    finally:
        if p.value:
            ole32.CoTaskMemFree(p)


# ------------------------------------------------------------------ small helpers (moved from desk_cat.pyw)
_lii = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))


def last_input_tick():
    """System-wide time of the last key/mouse event: one cheap call instead of scanning every key."""
    user32.GetLastInputInfo(ctypes.byref(_lii))
    return _lii.dwTime


def get_async_key_state(vk):
    return user32.GetAsyncKeyState(vk)


def cursor_pos():
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def work_area():
    """Primary monitor's work area (unchanged behaviour). Prefer work_area_for_point for new code."""
    r = wt.RECT()
    user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(r), 0)
    return r.left, r.top, r.right, r.bottom


def virtual_screen():
    return tuple(user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))       # x, y, w, h


def make_layered(widget, ex_add, ex_remove=WS_EX_APPWINDOW):
    """Tk thread only. Real top-level HWND of a Tk widget, with extended styles added/removed."""
    hwnd = user32.GetParent(widget.winfo_id()) or widget.winfo_id()
    ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, (ex | ex_add) & ~ex_remove)
    return hwnd


def reassert_topmost(hwnds):
    for hwnd in hwnds:
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)


_mutex = None


APP_USER_MODEL_ID = "al-nezad.DeskCat"


def set_app_user_model_id(app_id=APP_USER_MODEL_ID):
    """Give the process its own taskbar identity (before any window exists), so its windows group as
    "Desk Cat" with the cat icon instead of under pythonw.exe's Python icon. True on success."""
    try:
        return shell32.SetCurrentProcessExplicitAppUserModelID(app_id) == 0
    except (AttributeError, OSError):
        return False


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wt.DWORD)]


class PROPVARIANT(ctypes.Structure):                # only the VT_EMPTY / VT_LPWSTR shapes are used (24 bytes on x64)
    _fields_ = [("vt", ctypes.c_ushort), ("wReserved1", ctypes.c_ushort), ("wReserved2", ctypes.c_ushort),
                ("wReserved3", ctypes.c_ushort), ("pwszVal", VP), ("_pad", VP)]


_decl(ole32, "PropVariantClear", ctypes.c_long, ctypes.POINTER(PROPVARIANT))
_AUMID_FMTID = "{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"
PKEY_AppUserModel_RelaunchCommand = PROPERTYKEY(guid(_AUMID_FMTID), 2)
PKEY_AppUserModel_RelaunchIconResource = PROPERTYKEY(guid(_AUMID_FMTID), 3)
PKEY_AppUserModel_RelaunchDisplayNameResource = PROPERTYKEY(guid(_AUMID_FMTID), 4)
PKEY_AppUserModel_ID = PROPERTYKEY(guid(_AUMID_FMTID), 5)
IID_IPropertyStore = guid("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")
_APP_PKEYS = (("id", PKEY_AppUserModel_ID), ("relaunch_command", PKEY_AppUserModel_RelaunchCommand),
              ("icon", PKEY_AppUserModel_RelaunchIconResource),
              ("display_name", PKEY_AppUserModel_RelaunchDisplayNameResource))
# IPropertyStore vtable: IUnknown 0-2, GetCount 3, GetAt 4, GetValue 5, SetValue 6, Commit 7
_RELEASE, _GETVALUE, _SETVALUE, _COMMIT = 2, 5, 6, 7
_window_icons = {}                                   # hwnd -> (big, small) HICONs we set (freed when replaced)


def _com(obj, index, *argtypes):
    """Method `index` of the COM object `obj` (an interface pointer as int), as a callable taking obj first."""
    vtbl = ctypes.cast(VP(obj), ctypes.POINTER(ctypes.POINTER(VP))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, VP, *argtypes)(vtbl[index])


def _with_window_store(hwnd, work):
    """Run work(store) with the window's IPropertyStore; returns work's result, or None if unavailable."""
    hr_init = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    store = VP()
    try:
        if shell32.SHGetPropertyStoreForWindow(hwnd, ctypes.byref(IID_IPropertyStore), ctypes.byref(store)) != 0 \
                or not store.value:
            return None
        try:
            return work(store.value)
        finally:
            _com(store.value, _RELEASE)(store.value)
    except OSError:
        return None
    finally:
        if hr_init in (0, 1):                          # S_OK / S_FALSE: balance it (RPC_E_CHANGED_MODE: not ours)
            ole32.CoUninitialize()


def _set_props(store, values):
    """values: [(PROPERTYKEY, str | None)]; None writes VT_EMPTY (removes it). True if every write + Commit
    succeeded."""
    setv = _com(store, _SETVALUE, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))
    ok = True
    for key, value in values:
        pv = PROPVARIANT()
        buf = None
        if value is not None:
            buf = ctypes.create_unicode_buffer(value)
            pv.vt, pv.pwszVal = VT_LPWSTR, ctypes.addressof(buf)      # SetValue copies the string
        ok = setv(store, ctypes.byref(key), ctypes.byref(pv)) == 0 and ok
    return _com(store, _COMMIT)(store) == 0 and ok


def window_app_props(hwnd):
    """{'id', 'relaunch_command', 'icon', 'display_name'} as stored on the window (None when unset), or None."""
    def read(store):
        getv = _com(store, _GETVALUE, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))
        out = {}
        for name, key in _APP_PKEYS:
            pv = PROPVARIANT()
            if getv(store, ctypes.byref(key), ctypes.byref(pv)) == 0 and pv.vt == VT_LPWSTR and pv.pwszVal:
                out[name] = ctypes.wstring_at(pv.pwszVal)
            else:
                out[name] = None
            ole32.PropVariantClear(ctypes.byref(pv))
        return out
    return _with_window_store(hwnd, read)


def set_window_icon(hwnd, icon_path):
    """WM_SETICON ICON_BIG and ICON_SMALL from an .ico file, sized for the window's DPI. True if both loaded.
    The HICONs stay alive while the window may use them (replaced ones are destroyed)."""
    dpi = dpi_of(hwnd)

    def size(metric):
        if hasattr(_user32x, "GetSystemMetricsForDpi"):
            return _user32x.GetSystemMetricsForDpi(metric, dpi)
        return user32.GetSystemMetrics(metric)

    big = _user32x.LoadImageW(None, icon_path, IMAGE_ICON, size(SM_CXICON), size(SM_CXICON), LR_LOADFROMFILE)
    small = _user32x.LoadImageW(None, icon_path, IMAGE_ICON, size(SM_CXSMICON), size(SM_CXSMICON), LR_LOADFROMFILE)
    if not big or not small:
        for h in (big, small):
            if h:
                _user32x.DestroyIcon(h)
        return False
    _user32x.SendMessageW(hwnd, WM_SETICON, ICON_BIG, big)
    _user32x.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, small)
    for h in _window_icons.pop(hwnd, ()):
        if h not in (big, small):
            _user32x.DestroyIcon(h)
    _window_icons[hwnd] = (big, small)
    return True


def set_window_app_id(hwnd, app_id=APP_USER_MODEL_ID, icon_path=None, display_name="Desk Cat",
                      relaunch_command=None):
    """Give ONE window its own taskbar identity (Tk thread; call after the window exists, before or after map).

    Under Microsoft Store Python the process has package identity (AUMID
    "PythonSoftwareFoundation.Python.3.13_qbz5n2kfra8p0!PythonW"), so its windows group under the package and show
    the Python logo. A per-window System.AppUserModel.ID (SHGetPropertyStoreForWindow) separates the window.
    The relaunch icon/name are what a pinned button would use; Windows only honours them together with a
    RelaunchCommand (startup.relaunch_command()). With icon_path, WM_SETICON big/small is also sent from that .ico.
    True if the AppUserModel properties were written and committed. Call clear_window_app_id before the window
    is destroyed (documented requirement for these window properties)."""
    icon_path = os.path.abspath(icon_path) if icon_path else None
    values = [(PKEY_AppUserModel_ID, app_id)]
    if relaunch_command:
        values.append((PKEY_AppUserModel_RelaunchCommand, relaunch_command))
    if icon_path:
        values.append((PKEY_AppUserModel_RelaunchIconResource, "%s,0" % icon_path))
    if display_name:
        values.append((PKEY_AppUserModel_RelaunchDisplayNameResource, display_name))
    ok = bool(_with_window_store(hwnd, lambda store: _set_props(store, values)))
    if icon_path:
        set_window_icon(hwnd, icon_path)
    return ok


def clear_window_app_id(hwnd):
    """Remove the AppUserModel properties set by set_window_app_id (before the window is destroyed)."""
    return bool(_with_window_store(hwnd, lambda store: _set_props(store, [(k, None) for _, k in _APP_PKEYS])))


def acquire_single_instance(name="DeskCat.SingleInstance"):
    """True if this is the only instance. Fails open (True) if the mutex cannot be created, as today."""
    global _mutex
    h = kernel32.CreateMutexW(None, False, name)
    err = ctypes.get_last_error()
    if h and err == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(h)
        return False
    _mutex = h                          # held for the process lifetime
    return True


def signal_running_instance(class_names=(TRAY_CLASS, HOST_CLASS)):
    """From a second instance: ask the running one to open its settings. True if a host window was found."""
    for cls in class_names:
        hwnd = _user32x.FindWindowW(cls, None)
        if hwnd:
            pid = wt.DWORD()
            _user32x.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            _user32x.AllowSetForegroundWindow(pid.value)      # we were just launched, so we may pass it on
            return bool(_user32x.PostMessageW(hwnd, WM_APP_ACTIVATE, 0, 0))
    return False


def system_uses_light_theme():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return bool(winreg.QueryValueEx(k, "SystemUsesLightTheme")[0])
    except OSError:
        return False


# ------------------------------------------------------------------ layered window (pixel path unchanged)
def _dib_section(hdc, w, h):
    """32-bpp top-down DIB section. Returns (hbitmap, bits_ptr) or raises OSError (never a NULL bits pointer)."""
    bi = BITMAPINFOHEADER()
    bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.biWidth, bi.biHeight = w, -h                 # top-down
    bi.biPlanes, bi.biBitCount = 1, 32
    bits = VP()
    bmp = _gdi32x.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    if not bmp or not bits.value:
        err = ctypes.get_last_error()
        if bmp:
            gdi32.DeleteObject(bmp)
        raise OSError("CreateDIBSection failed for %dx%d (winerror %d)" % (w, h, err))
    return bmp, bits


class LayeredWindow:
    """Pushes a PIL RGBA image to a per-pixel-alpha window via UpdateLayeredWindow."""

    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.screen = user32.GetDC(None)
        self.mem = gdi32.CreateCompatibleDC(self.screen) if self.screen else None
        if not self.mem:
            raise OSError("GetDC/CreateCompatibleDC failed (winerror %d)" % ctypes.get_last_error())
        self.bmp = None
        self.bits = VP()
        self.size = None
        self.blend = BLENDFUNCTION(0, 0, 255, 1)        # AC_SRC_OVER, AC_SRC_ALPHA

    def _alloc(self, w, h):
        bmp, bits = _dib_section(self.mem, w, h)        # raises before anything is replaced
        gdi32.SelectObject(self.mem, bmp)
        if self.bmp:
            gdi32.DeleteObject(self.bmp)
        self.bmp, self.bits, self.size = bmp, bits, (w, h)

    def show(self, img, x, y):
        w, h = img.size
        if self.size != (w, h):
            self._alloc(w, h)
        data = img.convert("RGBa").tobytes("raw", "BGRa")   # premultiplied BGRA
        ctypes.memmove(self.bits, data, w * h * 4)
        return bool(user32.UpdateLayeredWindow(self.hwnd, self.screen, ctypes.byref(wt.POINT(int(x), int(y))),
                                               ctypes.byref(wt.SIZE(w, h)), self.mem, ctypes.byref(wt.POINT(0, 0)),
                                               0, ctypes.byref(self.blend), ULW_ALPHA))

    def close(self):
        if self.mem:
            gdi32.DeleteDC(self.mem)                    # releases the selected bitmap first
            self.mem = None
        if self.bmp:
            gdi32.DeleteObject(self.bmp)
            self.bmp = None
        if self.screen:
            user32.ReleaseDC(None, self.screen)
            self.screen = None
        self.size = None


# ------------------------------------------------------------------ icons (straight alpha, for the tray)
def hicon_from_bgra(w, h, data):
    """HICON from straight-alpha BGRA bytes (top-down). Caller owns it: DestroyIcon when done."""
    if len(data) != w * h * 4:
        raise ValueError("expected %d bytes, got %d" % (w * h * 4, len(data)))
    color, bits = _dib_section(None, w, h)
    mask = None
    try:
        ctypes.memmove(bits, data, len(data))
        mask_bytes = ctypes.create_string_buffer(((w + 15) // 16) * 2 * h)    # all zero, WORD-aligned rows
        mask = _gdi32x.CreateBitmap(w, h, 1, 1, mask_bytes)
        if not mask:
            raise OSError("CreateBitmap failed (winerror %d)" % ctypes.get_last_error())
        hicon = _user32x.CreateIconIndirect(ctypes.byref(ICONINFO(True, 0, 0, mask, color)))
        if not hicon:
            raise OSError("CreateIconIndirect failed (winerror %d)" % ctypes.get_last_error())
        return hicon
    finally:                                            # the icon holds its own copies
        gdi32.DeleteObject(color)
        if mask:
            gdi32.DeleteObject(mask)


def hicon_from_image(img):
    """HICON from a Pillow image (duck-typed). Pillow RGBA is straight alpha, as icons need (layered windows
    need premultiplied: never share this path with LayeredWindow.show)."""
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    w, h = img.size
    return hicon_from_bgra(w, h, img.tobytes("raw", "BGRA"))


def tray_icon_size():
    """Small-icon size for the notification area at the primary monitor's current DPI (16 at 100 %)."""
    dpi = 96
    try:
        mon = _user32x.MonitorFromPoint(wt.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
        x, y = wt.UINT(), wt.UINT()
        if shcore is not None and shcore.GetDpiForMonitor(mon, 0, ctypes.byref(x), ctypes.byref(y)) == 0:
            dpi = x.value
        if hasattr(_user32x, "GetSystemMetricsForDpi"):
            return _user32x.GetSystemMetricsForDpi(SM_CXSMICON, dpi)
    except Exception:
        pass
    return max(16, round(16 * dpi / 96))


# ------------------------------------------------------------------ monitors (fix for R1: dead zones)
Monitor = collections.namedtuple("Monitor", "rect work primary dpi")     # rects are (left, top, right, bottom)


def _monitor_info(hmon):
    mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    if not _user32x.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return None
    dpi = 0
    if shcore is not None:
        x, y = wt.UINT(), wt.UINT()
        if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(x), ctypes.byref(y)) == 0:     # MDT_EFFECTIVE_DPI
            dpi = x.value
    dpi = dpi or _system_dpi()
    r, w = mi.rcMonitor, mi.rcWork
    return Monitor((r.left, r.top, r.right, r.bottom), (w.left, w.top, w.right, w.bottom), bool(mi.dwFlags & 1), dpi)


def monitor_rects():
    """All monitors, physical pixels (the process is per-monitor DPI aware)."""
    found = []

    def cb(hmon, hdc, rect, lp):
        m = _monitor_info(hmon)
        if m:
            found.append(m)
        return True

    _user32x.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    return found


def work_area_for_point(x, y):
    """Work area (l, t, r, b) of the monitor containing (x, y), or the nearest one."""
    m = _monitor_info(_user32x.MonitorFromPoint(wt.POINT(int(x), int(y)), MONITOR_DEFAULTTONEAREST))
    return m.work if m else work_area()


def monitor_at(x, y):
    """(work_rect, dpi) of the monitor containing (x, y), or the nearest one. work_rect is (l, t, r, b)."""
    m = _monitor_info(_user32x.MonitorFromPoint(wt.POINT(int(x), int(y)), MONITOR_DEFAULTTONEAREST))
    return (m.work, m.dpi) if m else (work_area(), _system_dpi())


def _system_dpi():
    try:
        return _user32x.GetDpiForSystem() or 96
    except AttributeError:                             # before Windows 10 1607
        return 96


def dpi_of(hwnd):
    """DPI of the monitor a window is on (system DPI if unknown)."""
    try:
        return _user32x.GetDpiForWindow(hwnd) or _system_dpi()
    except AttributeError:
        return _system_dpi()


# ------------------------------------------------------------------ settings window / popup helpers (UI)
def hwnd_of(tk_widget):
    """Tk thread only. Real top-level HWND of a Tk toplevel (Tk's wrapper window)."""
    return user32.GetParent(tk_widget.winfo_id()) or tk_widget.winfo_id()


def set_ex_style(hwnd, add=0, remove=0):
    ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, (ex | add) & ~remove)


def round_corners(hwnd):
    """Windows 11 DWM rounded corners (~8 px) + system shadow. False on Windows 10 (square) or failure."""
    if dwmapi is None:
        return False
    v = ctypes.c_int(DWMWCP_ROUND)
    try:
        return dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(v), 4) == 0
    except (OSError, AttributeError):
        return False


def show_window(hwnd, show):
    """Show without activating (SW_SHOWNOACTIVATE) or hide (SW_HIDE). True if the window is now in the
    requested state (ShowWindow's own return value is the previous visibility, not success)."""
    _user32x.ShowWindow(hwnd, SW_SHOWNOACTIVATE if show else SW_HIDE)
    return bool(_user32x.IsWindowVisible(hwnd)) == bool(show)


def minimize(hwnd):
    _user32x.ShowWindow(hwnd, SW_MINIMIZE)


def foreground(hwnd):
    _user32x.SetForegroundWindow(hwnd)


def foreground_window():
    return _user32x.GetForegroundWindow()


def _overlap(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def _distance(a, b):
    dx = max(b[0] - a[2], a[0] - b[2], 0)
    dy = max(b[1] - a[3], a[1] - b[3], 0)
    return dx * dx + dy * dy


def clamp_to_visible(rect, monitors=None):
    """New (x, y) for a window rect (x, y, w, h) so it is on a real monitor.

    Picks the monitor with the largest overlap (or the nearest, if it overlaps none) and applies today's rule
    on that monitor only: up to half the width off either side, top edge on screen, at least the top third
    visible. With one monitor this is exactly the old clamp to the virtual screen (desk_cat.pyw 481-486)."""
    x, y, w, h = rect
    mons = monitor_rects() if monitors is None else monitors
    mons = [m.rect if isinstance(m, Monitor) else tuple(m) for m in mons]
    if not mons:
        return x, y
    r = (x, y, x + w, y + h)
    left, top, right, bottom = max(mons, key=lambda m: (_overlap(r, m), -_distance(r, m)))
    return max(left - w // 2, min(x, right - w // 2)), max(top, min(y, bottom - h // 3))


# ------------------------------------------------------------------ hidden host window on its own thread
HostEvent = collections.namedtuple("HostEvent", "kind x y")
# kinds: "select" (tray left click / keyboard), "menu" (tray right click / menu key; x, y = anchor),
# "activate" (a second instance was launched), "display" (resolution/monitors changed; x, y = primary size),
# "workarea" (taskbar moved/resized), "theme" (light/dark changed), "endsession", "tray" (x = 1 shown, 0 gone),
# "lock" / "unlock" (this session's workstation locked / unlocked),
# "display_off" / "display_on" (console display turned off / on; dimmed counts as on; the current state is sent
# once right after the host starts), "balloon_click" (the user clicked a TrayHost.notify notification).
# State-like kinds are coalesced by GROUP: at most one pending event per group, the latest one. So a burst can
# never fill the 64-entry queue and evict select/menu/activate/endsession, and a lock followed by an unlock
# before the Tk thread pumps leaves just "unlock" (the current state).
_COALESCE_GROUP = {"display": "display", "workarea": "workarea", "theme": "theme", "tray": "tray",
                   "lock": "session", "unlock": "session", "display_off": "power", "display_on": "power"}
_COALESCE = set(_COALESCE_GROUP)

_HOSTS = {}                                            # hwnd -> host, read by the class WNDPROC
_class_lock = threading.Lock()
_registered = set()


def _host_wndproc(hwnd, msg, wparam, lparam):
    try:
        host = _HOSTS.get(hwnd)
        if host is not None:
            r = host._handle(msg, wparam, lparam)
            if r is not None:
                return r
    except BaseException:                              # never let an exception cross the C boundary
        pass
    return _user32x.DefWindowProcW(hwnd, msg, wparam, lparam)


_WNDPROC = WNDPROC(_host_wndproc)                      # module lifetime: classes are never unregistered


def _ensure_class(name):
    with _class_lock:
        if name in _registered:
            return
        wc = WNDCLASSW(lpfnWndProc=_WNDPROC, hInstance=kernel32.GetModuleHandleW(None), lpszClassName=name)
        if not _user32x.RegisterClassW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err != ERROR_CLASS_ALREADY_EXISTS:
                raise OSError("RegisterClassW(%s) failed (winerror %d)" % (name, err))
        _registered.add(name)


def _signed16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


class HostWindow:
    """Hidden top-level window (never shown) with its own thread and GetMessageW loop.

    Top-level, not HWND_MESSAGE: message-only windows get no broadcasts (TaskbarCreated, WM_DISPLAYCHANGE,
    WM_SETTINGCHANGE). FindWindowW can find it, which `signal_running_instance` uses."""

    class_name = HOST_CLASS

    def __init__(self, on_event, wake, class_name=None):
        self._on_event, self._wake = on_event, wake
        if class_name:
            self.class_name = class_name
        self.hwnd = None
        self._thread = None
        self._q = collections.deque(maxlen=64)
        self._qlock = threading.Lock()                 # host thread appends, Tk thread drains
        self._pending = False
        self._stopping = False
        self._ready = threading.Event()
        self.error = None

    # ---- Tk thread
    def start(self, timeout=2.0):
        """Start the host thread; True once its window exists."""
        if self._thread is not None:
            return self.hwnd is not None
        self._stopping = False
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="DeskCat-" + self.class_name, daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout) or self.hwnd is None:
            self.stop(0.2)
            return False
        return True

    def post(self, msg, wparam=0, lparam=0):
        h = self.hwnd
        return bool(h) and bool(_user32x.PostMessageW(h, msg, wparam, lparam))

    def pump(self):
        """Tk thread: run on_event for every queued event. Returns how many."""
        self._pending = False
        with self._qlock:
            events = list(self._q)
            self._q.clear()
        for ev in events:
            try:
                self._on_event(ev)
            except Exception as ex:                    # one bad handler must not drop later events
                print("host event error:", type(ex).__name__, ex, file=sys.stderr)
        return len(events)

    def stop(self, timeout=0.5):
        """Close the window and end the thread. Never waits longer than `timeout`."""
        self._stopping = True
        t = self._thread
        if t is None:
            return
        self.post(WM_CLOSE)
        if t is not threading.current_thread():
            t.join(timeout)
        if t.is_alive():
            self._abandon()                            # thread stuck (e.g. inside wake): clean up from here
        self._thread = None

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive() and self.hwnd is not None

    # ---- host thread
    def _run(self):
        hwnd = None
        try:
            _ensure_class(self.class_name)
            hwnd = _user32x.CreateWindowExW(WS_EX_TOOLWINDOW, self.class_name, "Desk Cat", WS_POPUP, 0, 0, 0, 0,
                                          None, None, kernel32.GetModuleHandleW(None), None)
            if not hwnd:
                raise OSError("CreateWindowExW failed (winerror %d)" % ctypes.get_last_error())
            _HOSTS[hwnd] = self
            self.hwnd = hwnd
            self._on_create()
        except Exception as ex:
            self.error = ex
            if hwnd:
                _HOSTS.pop(hwnd, None)
                _user32x.DestroyWindow(hwnd)
            self.hwnd = None
            self._ready.set()
            return
        self._ready.set()
        msg = MSG()
        while _user32x.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:          # 0 = WM_QUIT, -1 = error
            _user32x.TranslateMessage(ctypes.byref(msg))
            _user32x.DispatchMessageW(ctypes.byref(msg))
        _HOSTS.pop(hwnd, None)
        self.hwnd = None

    def _emit(self, kind, x=0, y=0):
        """Host thread. Coalescing kinds keep at most ONE pending event, with the latest payload, at the
        position of the latest occurrence (an older one is dropped even if other events came in between)."""
        ev = HostEvent(kind, x, y)
        group = _COALESCE_GROUP.get(kind)
        with self._qlock:
            if group is not None:
                for old in [e for e in self._q if _COALESCE_GROUP.get(e.kind) == group]:
                    self._q.remove(old)
            self._q.append(ev)
        if not self._pending and not self._stopping:
            self._pending = True
            try:
                self._wake()                           # cross-thread root.after: fine here, this is not Tk's thread
            except Exception:
                self._pending = False                  # the next event tries again

    def _handle(self, msg, wparam, lparam):
        if msg == WM_APP_ACTIVATE:
            self._emit("activate")
            return 0
        if msg == WM_DISPLAYCHANGE:
            self._emit("display", lparam & 0xFFFF, (lparam >> 16) & 0xFFFF)
            return 0
        if msg == WM_SETTINGCHANGE:
            if wparam == SPI_SETWORKAREA:
                self._emit("workarea")
            elif lparam and ctypes.wstring_at(lparam) == "ImmersiveColorSet":
                self._emit("theme")
            return 0
        if msg == WM_ENDSESSION:
            if wparam:
                self._emit("endsession")
            return 0
        if msg == WM_WTSSESSION_CHANGE:
            if wparam == WTS_SESSION_LOCK:
                self._emit("lock")
            elif wparam == WTS_SESSION_UNLOCK:
                self._emit("unlock")
            return 0
        if msg == WM_POWERBROADCAST:
            if wparam == PBT_POWERSETTINGCHANGE and lparam:
                pbs = POWERBROADCAST_SETTING.from_address(lparam)
                if bytes(pbs.PowerSetting) == bytes(GUID_CONSOLE_DISPLAY_STATE) and pbs.DataLength >= 1:
                    self._emit("display_off" if pbs.Data[0] == 0 else "display_on")
            return 1                                   # TRUE: power messages expect it
        if msg == WM_TIMER and wparam == SESSION_RETRY_TIMER:
            self._register_session()
            return 0
        if msg == WM_CLOSE:
            try:
                self._on_destroy()
            finally:
                _user32x.DestroyWindow(self.hwnd)
            return 0
        if msg == WM_DESTROY:
            _user32x.PostQuitMessage(0)
            return 0
        return None

    def _on_create(self):
        """Host thread, right after the window exists. Subclasses must call super()._on_create()."""
        self._session_registered = False
        self._session_tries = 0
        self._register_session()
        self._power_handle = _user32x.RegisterPowerSettingNotification(
            self.hwnd, ctypes.byref(GUID_CONSOLE_DISPLAY_STATE), DEVICE_NOTIFY_WINDOW_HANDLE) or None

    def _register_session(self):
        """WTSRegisterSessionNotification can fail early at logon (session service not ready): retry every 5 s,
        up to 12 times. Without it the app simply never gets lock/unlock events."""
        if self._session_registered or wtsapi32 is None:
            _user32x.KillTimer(self.hwnd, SESSION_RETRY_TIMER)
            return
        self._session_tries += 1
        if wtsapi32.WTSRegisterSessionNotification(self.hwnd, NOTIFY_FOR_THIS_SESSION):
            self._session_registered = True
            _user32x.KillTimer(self.hwnd, SESSION_RETRY_TIMER)
        elif self._session_tries == 1:
            _user32x.SetTimer(self.hwnd, SESSION_RETRY_TIMER, 5000, None)
        elif self._session_tries >= 12:
            _user32x.KillTimer(self.hwnd, SESSION_RETRY_TIMER)

    def _on_destroy(self):
        """Host thread, on WM_CLOSE before DestroyWindow. Subclasses must call super()._on_destroy()."""
        _user32x.KillTimer(self.hwnd, SESSION_RETRY_TIMER)
        if getattr(self, "_session_registered", False):
            wtsapi32.WTSUnRegisterSessionNotification(self.hwnd)
            self._session_registered = False
        h, self._power_handle = getattr(self, "_power_handle", None), None
        if h:
            _user32x.UnregisterPowerSettingNotification(h)

    @property
    def notifications(self):
        """(session lock/unlock registered, display power registered), for status/diagnostics."""
        return bool(getattr(self, "_session_registered", False)), bool(getattr(self, "_power_handle", None))

    def _abandon(self):
        pass


class DisplayWatcher(HostWindow):
    """Display/work-area/theme notifications when no tray icon is wanted. TrayHost emits the same events."""


class TrayHost(HostWindow):
    """Notification-area icon (numeric ID, no GUID: a GUID is bound to the exe path).

        tray = TrayHost(on_event, wake)          # on_event(HostEvent) runs on the Tk thread, from tray.pump()
        tray.start(pil_image, "Desk Cat")        # False: host window could not be created (icon pending is OK)
        tray.set_icon(pil_image); tray.set_tip("Desk Cat (paused)")
        tray.stop()                              # NIM_DELETE; also call from main()'s finally
    """

    class_name = TRAY_CLASS

    def __init__(self, on_event, wake, uid=1, class_name=None):
        super().__init__(on_event, wake, class_name)
        self.uid = uid
        self._hicon = None
        self._tip = "Desk Cat"
        self._nid_lock = threading.Lock()
        self._taskbar_msg = 0
        self._last_select = -1.0
        self._info = None                              # (title, text, NIIF flags) for the next WM_APP_NOTIFY
        self._balloon_icon = None
        self.visible = False                           # icon currently in the notification area

    # ---- Tk thread
    def start(self, icon_img, tip="Desk Cat", timeout=2.0):
        try:
            self._hicon = hicon_from_image(icon_img)
        except (OSError, ValueError) as ex:
            self.error = ex
            return False
        self._tip = tip
        if not super().start(timeout):
            self._destroy_icon()
            return False
        return True

    def set_icon(self, img):
        try:
            h = hicon_from_image(img)
        except (OSError, ValueError):
            return False
        if not self.post(WM_APP_SET_ICON, h):
            _user32x.DestroyIcon(h)
            return False
        return True

    def set_tip(self, tip):
        self._tip = tip                                # str assignment is atomic; read on the host thread
        return self.post(WM_APP_SET_TIP)

    def notify(self, title, text, icon_img=None):
        """Tk thread. Show a notification from the tray icon (a toast on Windows 10/11). False if the icon is not
        in the tray or the host is gone. With icon_img: NIIF_USER + NIIF_LARGE_ICON (resized to SM_CXICON),
        else NIIF_INFO. NIIF_RESPECT_QUIET_TIME is always set; Windows decides whether it is shown (quiet
        hours, Focus Assist / Do not disturb, the user's notification settings). A click on it gives a
        "balloon_click" event; timeouts and dismissals give no event."""
        if not self.visible:
            return False
        h = 0
        if icon_img is not None:
            try:
                side = user32.GetSystemMetrics(SM_CXICON)
                img = icon_img if icon_img.size == (side, side) else icon_img.resize((side, side))
                h = hicon_from_image(img)
            except (OSError, ValueError, AttributeError):
                h = 0
        flags = (NIIF_USER | NIIF_LARGE_ICON if h else NIIF_INFO) | NIIF_RESPECT_QUIET_TIME
        self._info = (str(title)[:63], str(text)[:255], flags)       # tuple assignment is atomic
        if not self.post(WM_APP_NOTIFY, h):
            if h:
                _user32x.DestroyIcon(h)
            return False
        return True

    # ---- host thread
    def _nim(self, op, flags=0, info=None):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd, nid.uID, nid.uFlags = self.hwnd, self.uid, flags
        nid.uCallbackMessage = WM_APP_TRAY
        nid.hIcon = self._hicon
        nid.szTip = self._tip[:127]
        nid.uVersion = NOTIFYICON_VERSION_4
        if info is not None:
            nid.szInfoTitle, nid.szInfo, nid.dwInfoFlags = info[0], info[1], info[2]
            nid.hBalloonIcon = self._balloon_icon
        with self._nid_lock:
            return bool(shell32.Shell_NotifyIconW(op, ctypes.byref(nid)))

    def _add(self):
        flags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
        ok = self._nim(NIM_ADD, flags) or self._nim(NIM_MODIFY, flags)     # MODIFY: Explorer kept our icon
        if ok:
            self._nim(NIM_SETVERSION)
            _user32x.KillTimer(self.hwnd, RETRY_TIMER)
        else:
            _user32x.SetTimer(self.hwnd, RETRY_TIMER, 2000, None)            # shell not ready yet: retry
        if ok != self.visible:
            self.visible = ok
            self._emit("tray", int(ok))

    def _on_create(self):
        super()._on_create()                           # lock/unlock + display power notifications
        self._taskbar_msg = _user32x.RegisterWindowMessageW("TaskbarCreated")
        self._add()

    def _handle(self, msg, wparam, lparam):
        if msg == WM_APP_TRAY:
            ev = lparam & 0xFFFF
            x, y = _signed16(wparam), _signed16(wparam >> 16)
            if ev in (NIN_SELECT, NIN_KEYSELECT):
                now = time.perf_counter()
                if now - self._last_select > 0.3:      # Enter can deliver NIN_KEYSELECT twice
                    self._emit("select", x, y)
                self._last_select = now
            elif ev == WM_CONTEXTMENU:
                self._emit("menu", x, y)
            elif ev == NIN_BALLOONUSERCLICK:
                self._emit("balloon_click")
            return 0                                   # NIN_BALLOONTIMEOUT / HIDE / SHOW: no event
        if self._taskbar_msg and msg == self._taskbar_msg:                  # Explorer restarted
            self.visible = False
            self._add()
            return 0
        if msg == WM_TIMER and wparam == RETRY_TIMER:
            if self.visible:
                _user32x.KillTimer(self.hwnd, RETRY_TIMER)
            else:
                self._add()
            return 0
        if msg == WM_APP_SET_ICON:
            old, self._hicon = self._hicon, wparam
            if self.visible:
                self._nim(NIM_MODIFY, NIF_ICON)
            if old and old != wparam:
                _user32x.DestroyIcon(old)
            return 0
        if msg == WM_APP_SET_TIP:
            if self.visible:
                self._nim(NIM_MODIFY, NIF_TIP | NIF_SHOWTIP)
            return 0
        if msg == WM_APP_NOTIFY:
            old, self._balloon_icon = self._balloon_icon, (wparam or None)
            info = self._info
            if self.visible and info:
                self._nim(NIM_MODIFY, NIF_INFO, info)
            if old and old != wparam:
                _user32x.DestroyIcon(old)
            return 0
        return super()._handle(msg, wparam, lparam)

    def _on_destroy(self):
        _user32x.KillTimer(self.hwnd, RETRY_TIMER)
        self._remove()
        self._destroy_icon()
        super()._on_destroy()

    def _remove(self):
        if self.hwnd:
            self._nim(NIM_DELETE)
        self.visible = False

    def _abandon(self):                                # host thread did not exit in time
        self._remove()

    def _destroy_icon(self):
        for attr in ("_hicon", "_balloon_icon"):
            h = getattr(self, attr)
            setattr(self, attr, None)
            if h:
                _user32x.DestroyIcon(h)
