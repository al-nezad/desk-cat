"""
Desk Cat: a tiny always-on-top cat that types when you type, plus a pet mouse that chases your cursor.

- Any key press: the cat taps a paw and a keycap pops up (letters/digits only).
- Mouse move: the little (animal) mouse runs after the cursor; the cat's eyes follow it.
  Stop moving and the mouse runs home beside the keyboard and sits facing you.
- Mouse click: the little mouse hops.
- Hover + wiggle the cursor over its head: it gets petted (happy eyes, hearts).
- No input for a while: it naps. Any input wakes it.
- Typing into a native Windows password box: eyes closed, no letters shown.

Drag the cat to move it. Right-click it for coats, size, desk colours, green screen,
start-with-Windows and quit. Settings: %APPDATA%\\DeskCat\\settings.json

Input is read by polling key/mouse state (GetAsyncKeyState); nothing is logged or saved.
Needs: Windows, Python 3, pip install pillow
Run:   pythonw desk_cat.pyw
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import catart as A  # noqa: E402,F401

# The app lives in the deskcat/ package. These names are re-exported for the dev/bench tools that load
# this file (golden.py, micro.py, bench2.py, loopcheck.py, ...).
from deskcat.app import DeskCat  # noqa: E402
from deskcat.config import CFG, CFG_DIR, COAT_NAMES, DEFAULTS, SIZES, load_cfg, save_cfg  # noqa: E402,F401
from deskcat.critter import Critter  # noqa: E402,F401
from deskcat.geometry import CRIT, CRIT_SCALE, HEAD, RH, RW, SS, X0, Y0  # noqa: E402,F401
from deskcat.render import CritCtx, WinCtx  # noqa: E402,F401
from deskcat.startup import STARTUP_LNK  # noqa: E402,F401
from deskcat.timing import (CAT_BLINK, FRAME, IDLE_POLL_MS, MOUSE_BLINK, MOUSE_EAR,  # noqa: E402,F401
                            MOUSE_SNIFF, TAIL_BURST, in_window)
from deskcat.win32 import (LayeredWindow, acquire_single_instance, cursor_pos, gdi32,  # noqa: E402,F401
                           kernel32, last_input_tick, set_app_user_model_id, signal_running_instance,
                           user32, winmm, work_area)


def main():
    if not acquire_single_instance("DeskCat.SingleInstance"):   # already running:
        if not signal_running_instance():                    # the running copy opens its settings;
            user32.MessageBoxW(None, "Desk Cat is already running.\n\nQuit the running cat (right-click it) "
                               "and start Desk Cat again.", "Desk Cat", 0x40)   # an old version: no host window
        return
    set_app_user_model_id()                                     # own taskbar icon, not Python's
    app = DeskCat()
    try:
        app.start()                                             # threads start once mainloop runs
        app.root.mainloop()
    finally:
        app.stop()                                              # idempotent: tray, timer, raw input, 1 ms period


if __name__ == "__main__":
    main()
