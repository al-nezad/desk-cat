"""Win32 via ctypes: DLL handles, structs, the layered-window pusher and small queries.

Importing this module sets per-monitor DPI awareness (as the monolith did at import time)."""
import ctypes
import ctypes.wintypes as wt

# ------------------------------------------------------------------ win32
user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32
winmm = ctypes.windll.winmm                     # timeBeginPeriod(1) only while animating (see DeskCat.set_active)
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    user32.SetProcessDPIAware()

VP = ctypes.c_void_p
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
gdi32.CreateCompatibleDC.restype = VP
gdi32.CreateCompatibleDC.argtypes = [VP]
gdi32.CreateDIBSection.restype = VP
gdi32.CreateDIBSection.argtypes = [VP, VP, ctypes.c_uint, ctypes.POINTER(VP), VP, wt.DWORD]
gdi32.SelectObject.restype = VP
gdi32.SelectObject.argtypes = [VP, VP]
gdi32.DeleteObject.argtypes = [VP]
kernel32.CreateMutexW.restype = VP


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


user32.UpdateLayeredWindow.argtypes = [VP, VP, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE), VP,
                                       ctypes.POINTER(wt.POINT), wt.DWORD, ctypes.POINTER(BLENDFUNCTION),
                                       wt.DWORD]
user32.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.POINTER(GUITHREADINFO)]

GWL_EXSTYLE, GWL_STYLE = -20, -16
WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_APPWINDOW = 0x80000, 0x80, 0x8, 0x40000
ES_PASSWORD = 0x20
HWND_TOPMOST = VP(-1)


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


_lii = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))


def last_input_tick():
    """System-wide time of the last key/mouse event: one cheap call instead of scanning every key."""
    user32.GetLastInputInfo(ctypes.byref(_lii))
    return _lii.dwTime


class LayeredWindow:
    """Pushes a PIL RGBA image to a per-pixel-alpha window via UpdateLayeredWindow."""

    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.screen = user32.GetDC(None)
        self.mem = gdi32.CreateCompatibleDC(self.screen)
        self.bmp = None
        self.bits = VP()
        self.size = None
        self.blend = BLENDFUNCTION(0, 0, 255, 1)        # AC_SRC_OVER, AC_SRC_ALPHA

    def _alloc(self, w, h):
        bi = BITMAPINFOHEADER()
        bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.biWidth, bi.biHeight = w, -h                 # top-down
        bi.biPlanes, bi.biBitCount = 1, 32
        bmp = gdi32.CreateDIBSection(self.mem, ctypes.byref(bi), 0, ctypes.byref(self.bits), None, 0)
        gdi32.SelectObject(self.mem, bmp)
        if self.bmp:
            gdi32.DeleteObject(self.bmp)
        self.bmp, self.size = bmp, (w, h)

    def show(self, img, x, y):
        w, h = img.size
        if self.size != (w, h):
            self._alloc(w, h)
        data = img.convert("RGBa").tobytes("raw", "BGRa")   # premultiplied BGRA
        ctypes.memmove(self.bits, data, w * h * 4)
        user32.UpdateLayeredWindow(self.hwnd, self.screen, ctypes.byref(wt.POINT(int(x), int(y))),
                                   ctypes.byref(wt.SIZE(w, h)), self.mem, ctypes.byref(wt.POINT(0, 0)),
                                   0, ctypes.byref(self.blend), 2)


def cursor_pos():
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def work_area():
    r = wt.RECT()
    user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)
    return r.left, r.top, r.right, r.bottom


WS_EX_TRANSPARENT, WS_EX_NOACTIVATE = 0x20, 0x08000000
