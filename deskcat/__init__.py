"""Desk Cat application package. Entry point: desk_cat.pyw (kept forever; users' shortcuts use it).

Module map (owner role in brackets; see desk_cat_dev/team/PHASE2_DECISIONS.md):
  win32 [Platform]      ctypes declarations, LayeredWindow, cursor/work-area/last-input helpers
  privacy [Input]       password_focused()
  paths [Lead]          APP_DIR, ENTRY, resource_path()
  config [Architecture] DEFAULTS, SIZES, COAT_NAMES, load_cfg/save_cfg
  startup [Platform]    Start-with-Windows shortcut
  timing [Animation]    frame/idle constants, shared animation windows
  geometry [Lead]       reel-space crop, supersample, head and critter canvas constants
  render [Graphics]     WinCtx/CritCtx, cat layers, render(), signature()
  mouse_art [Graphics]  the animal mouse's two poses
  critter [Behaviour]   the animal mouse's window and chase physics
  input_poll [Input]    polling input (keys, quick taps, mouse, buttons, password)
  behaviour [Behaviour] state(), wag(), hearts, animating()
  scheduler [Animation] set_active(), draw_frame(), tick()
  ui_menu [UI]          right-click menu
  contracts [Lead]      shared types (InputEvent, AppController, FrameState)
  app [Lead]            DeskCat: orchestration + the facade the bench tools use
"""
import os as _os

try:                                   # written by CI (release.yml) before PyInstaller: "1.1.0"
    from ._version import __version__
except ImportError:                    # source checkout: the VERSION series + "-dev"
    try:
        with open(_os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "VERSION"),
                  encoding="utf-8") as _f:
            __version__ = _f.read().strip() + "-dev"
    except OSError:
        __version__ = "dev"
