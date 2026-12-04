"""Test doubles for the UI tests (no test cases here): a FakeController implementing contracts.AppController.

Previews come from deskcat.previews (Graphics) when it is present, else from a small Pillow placeholder,
so the UI tests do not depend on other branches.
"""
import time

from tests import helpers  # noqa: F401  (isolation first: temp APPDATA, withdrawn Tk windows)

from PIL import Image, ImageDraw

try:
    from deskcat import previews
except ImportError:
    previews = None

DEFAULTS = dict(schema=2, coat="pepper", size="Normal", desk="classic", letters=True, green=False, x=None, y=None,
                nap_after=45, input_backend="poll", paused=False, hidden_until=None, first_run=False)
SIZES = {"Big": 0.35, "Normal": 0.24, "Small": 0.18, "Mini": 0.13}


class FakeController:
    """Records every call in .calls; notifies subscribers synchronously, like the app on the Tk thread."""

    def __init__(self, **overrides):
        self.cfg = dict(DEFAULTS, **overrides)
        self.subs = []
        self.calls = []
        self.startup = False
        self.hidden = False
        self.save_ok = True
        self.tray = True
        self.update = dict(state="none", current="1.1.0", latest=None, notes="", size=0, progress=0.0, error=None,
                           checked_at=None, supported=True, auto=True)

    def _log(self, *a):
        self.calls.append(a)

    def _notify(self):
        for fn in list(self.subs):
            fn(self.settings())

    def settings(self):
        return dict(self.cfg)

    def set_settings(self, **changes):
        self._log("set_settings", changes)
        self.cfg.update(changes)
        if "update_check" in changes:
            self.update["auto"] = bool(changes["update_check"])
        self._notify()

    def subscribe(self, fn):                      # contract: returns an unsubscribe callable
        self.subs.append(fn)
        return lambda: self.subs.remove(fn) if fn in self.subs else None

    def startup_enabled(self):
        return self.startup

    def set_startup(self, on):
        self._log("set_startup", on)
        self.startup = bool(on)
        return True

    def reset_position(self):
        self._log("reset_position")

    def hide_for(self, seconds):
        self._log("hide_for", seconds)
        self.hidden = True
        self.cfg["hidden_until"] = time.time() + seconds if seconds else None
        self._notify()

    def unhide(self):
        self._log("unhide")
        self.hidden = False
        self.cfg["hidden_until"] = None
        self._notify()

    def is_hidden(self):
        return self.hidden

    def set_paused(self, on):
        self._log("set_paused", on)
        self.cfg["paused"] = bool(on)
        self._notify()

    def is_paused(self):
        return bool(self.cfg["paused"])

    def has_tray(self):
        return self.tray

    def last_save_ok(self):
        return self.save_ok

    def open_settings(self, page=None):
        self._log("open_settings", page) if page else self._log("open_settings")

    def update_info(self):
        return dict(self.update)

    def set_update(self, **changes):
        """Test helper: change the update state and notify, like the app's updater does."""
        self.update.update(changes)
        self._notify()

    def check_updates_now(self):
        self._log("check_updates_now")

    def install_update(self):
        self._log("install_update")

    def call_soon(self, fn):
        fn()

    def quit(self):
        self._log("quit")

    def preview(self, coat, desk, size="Normal", mouse=True):
        if previews is not None:
            return previews.render_preview(coat, desk, size) if mouse else previews.coat_tile(coat, desk, 128)
        f = SIZES.get(size, 0.24) / 0.24
        w, h = round(194 * f) + (round(14 * f) if mouse else 0), round(201 * f)
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.ellipse((w * .35, h * .2, w * .8, h * .6), fill=(20, 20, 20, 255))
        d.rounded_rectangle((w * .2, h * .75, w * .95, h * .95), 6, fill=(250, 247, 240, 255))
        return im

    def head_icon(self, px):
        if previews is not None:
            return previews.tray_icon(self.cfg["coat"], px)
        im = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse((1, 1, px - 2, px - 2), fill=(20, 20, 20, 255))
        return im
