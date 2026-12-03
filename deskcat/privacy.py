"""Password-field detection (native Win32 edits with ES_PASSWORD)."""
import ctypes

from .win32 import ES_PASSWORD, GUITHREADINFO, GWL_STYLE, user32


def password_focused():
    gi = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    if not user32.GetGUIThreadInfo(0, ctypes.byref(gi)) or not gi.hwndFocus:
        return False
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(gi.hwndFocus, buf, 64)
    if "edit" not in buf.value.lower():
        return False
    return bool(user32.GetWindowLongPtrW(gi.hwndFocus, GWL_STYLE) & ES_PASSWORD)
