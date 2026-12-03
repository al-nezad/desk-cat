"""Notification-area (tray) icon: the cat head of the current coat.

Wraps Platform's ``win32.TrayHost`` (own thread + hidden top-level window; events are queued there and run
on the Tk thread from ``pump()``). Nothing here runs on the host thread.

    tray = Tray(ctl, wake, icon_fn, root=root, on_system=app.on_system_event)
    tray.start()          # False if the host window could not be created (the app runs on without a tray)
    tray.pump()           # Tk thread, after every wake() (the coalesced Waker kick)
    tray.set_icon()       # coat changed (icon) / paused or hidden changed (tooltip)
    tray.stop()           # quit and main()'s finally: removes the icon

Tooltip: "Desk Cat", plus " (hidden)" or " (paused)", plus " (settings not saved)" after a failed save.

Events: left click / keyboard select and a second app launch ("activate") open the settings window;
right click / menu key opens the styled popup at the anchor point; "display", "workarea", "theme" and
"endsession" go to ``on_system(kind, x, y)``; "display"/"theme" also re-render the icon (DPI or taskbar
colour may have changed).
"""
import sys

from . import ui_popup_menu
from . import win32

TIP = "Desk Cat"


class Tray:
    def __init__(self, ctl, wake, icon_fn, *, root=None, on_system=None, host_factory=None, show_menu=None):
        """icon_fn(px) -> RGBA cat head (Graphics' previews.tray_icon for the current coat).
        host_factory / show_menu exist for tests (default: win32.TrayHost / ui_popup_menu.show_app_menu)."""
        self.ctl, self.wake, self.icon_fn, self.root = ctl, wake, icon_fn, root
        self.on_system = on_system
        self._host_factory = host_factory
        self._show_menu = show_menu
        self.host = None
        self.visible = False
        self._tip = None

    # ------------------------------------------------------------------ lifecycle (Tk thread)
    def start(self):
        if self.host is not None:
            return True
        factory = self._host_factory or win32.TrayHost
        host = factory(self._on_event, self.wake)
        if not host.start(self._icon(), self.tip()):
            print("tray: not available:", getattr(host, "error", None), file=sys.stderr)
            return False
        self.host = host
        self._tip = self.tip()
        return True

    def pump(self):
        return self.host.pump() if self.host is not None else 0

    def set_icon(self):
        """Re-render the icon (coat may have changed) and refresh the tooltip."""
        if self.host is None:
            return
        self.host.set_icon(self._icon())
        self.refresh_tip()

    def refresh_tip(self):
        if self.host is None:
            return
        tip = self.tip()
        if tip != self._tip:
            self._tip = tip
            self.host.set_tip(tip)

    def stop(self):
        ui_popup_menu.close_app_menu()
        host, self.host = self.host, None
        if host is not None:
            host.stop()
        self.visible = False

    # ------------------------------------------------------------------ helpers
    def tip(self):
        tip = TIP
        if self.ctl.is_hidden():
            tip += " (hidden)"
        elif self.ctl.is_paused():
            tip += " (paused)"
        if not self.ctl.last_save_ok():
            tip += " (settings not saved)"
        return tip

    def _icon(self):
        return self.icon_fn(win32.tray_icon_size())

    # ------------------------------------------------------------------ host events (Tk thread, from pump)
    def _on_event(self, ev):
        kind = ev.kind
        if kind in ("select", "activate"):
            ui_popup_menu.close_app_menu()
            self.ctl.open_settings()
        elif kind == "menu":
            show = self._show_menu or ui_popup_menu.show_app_menu
            show(self.root, self.ctl, ev.x, ev.y, header_icon=self.icon_fn(20))
        elif kind == "tray":
            self.visible = bool(ev.x)
        else:                                           # display / workarea / theme / endsession
            if kind in ("display", "theme"):
                self.set_icon()
            if self.on_system is not None:
                self.on_system(kind, ev.x, ev.y)
