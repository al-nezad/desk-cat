"""Privacy rules for key input (owner: Input & Privacy).

- Only A-Z and 0-9 (top row and numpad) ever get a label, always uppercase. No characters, case,
  shift state, scan codes or key order leave the input modules.
- A label is dropped at the source when "Show key letters" is off or a native Win32 password edit
  (ES_PASSWORD) has keyboard focus at the moment of the key press.
- Nothing typed is logged, stored or sent.
"""
import ctypes

from . import win32

KEY_LABEL = {**{v: chr(v) for v in range(0x30, 0x3A)},          # top-row digits
             **{v: chr(v) for v in range(0x41, 0x5B)},          # letters (VK codes are uppercase ASCII)
             **{v: str(v - 0x60) for v in range(0x60, 0x6A)}}   # numpad digits


def label_for(vk):
    """Keycap text for a virtual key, or None for anything outside the whitelist."""
    return KEY_LABEL.get(vk)


def redact(label, letters_enabled, password):
    """The label that may be shown: None when letters are off or a password box has focus."""
    return label if letters_enabled and not password else None


def password_focused():
    """True when the system-wide keyboard focus is a native Win32 password edit.

    Class name contains "edit" and the style has ES_PASSWORD. About 2 us per call (measured in
    Phase 1), so it runs on every key press. Safe to call from any thread.
    """
    gi = win32.GUITHREADINFO(cbSize=ctypes.sizeof(win32.GUITHREADINFO))
    if not win32.user32.GetGUIThreadInfo(0, ctypes.byref(gi)) or not gi.hwndFocus:
        return False
    buf = ctypes.create_unicode_buffer(64)
    win32.user32.GetClassNameW(gi.hwndFocus, buf, 64)
    if "edit" not in buf.value.lower():
        return False
    return bool(win32.user32.GetWindowLongPtrW(gi.hwndFocus, win32.GWL_STYLE) & win32.ES_PASSWORD)
