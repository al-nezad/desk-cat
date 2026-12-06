"""DeskCat: wires the subsystems together and keeps the method facade the bench tools rely on
(DeskCat() zero-arg and side-effect light; state/render/poll/tick/draw_frame/... are methods looked up
at call time). DeskCat.start() (called only by main(), once mainloop runs) starts the threads: frame
timer, raw input (if configured) and the tray. It also implements contracts.AppController for the
settings window, the styled popup menu and the tray."""
import os
import sys
import time
import tkinter as tk
from collections import OrderedDict

from . import (__version__, ai, behaviour, config, input_poll, input_raw, previews, render as rendering, scheduler,
               paths, startup, tray as tray_mod, ui_chat, ui_menu, ui_popup_menu, ui_settings, updater, win32)
from .config import SIZES, load_cfg, save_cfg
from .critter import Critter
from .geometry import HEAD, RH, RW, X0, Y0
from .win32 import (GWL_EXSTYLE, HWND_TOPMOST, WS_EX_APPWINDOW, WS_EX_LAYERED, WS_EX_TOOLWINDOW,
                    WS_EX_TOPMOST, LayeredWindow, cursor_pos, last_input_tick, work_area)

HIDE_CHECK_S = 1.0                     # while hidden: how often the timed hide is checked
SAVE_DEBOUNCE_MS = 400                 # nap slider: save once it stops moving
UPDATE_FIRST_CHECK_MS = 60_000         # automatic update check: a minute after start, then hourly 'is it due?'
UPDATE_POLL_MS = 3_600_000
CACHE_CLEAN_MS = 30_000                # after an update: delete the downloaded installer once it has finished
AI_RESCAN_S = 5.0                      # Settings → AI looks for AI apps again when opened, at most this often


def _no_wake():
    return None


class DeskCat:
    def __init__(self):
        self.cfg = load_cfg()
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.geometry("10x10+0+0")
        self.root.update_idletasks()
        self.hwnd = win32.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        ex = win32.user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        ex = (ex | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST) & ~WS_EX_APPWINDOW
        win32.user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, ex)
        self.win = LayeredWindow(self.hwnd)

        self.k = SIZES.get(self.cfg["size"], SIZES["Normal"])
        w, h = self.win_size()
        L, T, R, B = work_area()
        if self.cfg["x"] is None:
            self.x, self.y = R - w - 20, B - h
        else:
            self.x, self.y = self.cfg["x"], self.cfg["y"]
        self.clamp_to_screen()

        now = time.perf_counter()
        self.keys_down = set()                        # legacy input_poll.poll / bench tools read these three
        self.buttons = {1: False, 2: False}
        self.last_li = last_input_tick()
        self.cursor = cursor_pos()
        behaviour.init_fields(self, now, self.cursor, time.time())   # taps .. password, paused, hidden_until
        self.drag = None
        self.last_sig = None
        self.active = False                           # renderer awake (frame deadlines running)
        self.next_frame = 0.0
        self.static_frames = 0
        self.last_topmost = 0.0
        self.cache = OrderedDict()
        self.save_failed = False                      # last settings save failed (UI may show it)
        self.input = input_poll.PollInputSource()     # side-effect free; start() may swap in raw input
        self.input.labels_enabled = self.cfg["letters"]
        self.settings_win = None
        self.tray = None
        self._subs = []
        self._started = False
        self._shown = True                            # cat + mouse windows visible (False while hidden)
        self._last_hide_check = 0.0
        self._save_job = None
        self._dark = set()                            # {"lock", "display_off"} while nobody can see the cat
        self.watcher = None                           # display/activate events when there is no tray
        self.updater = updater.Updater(__version__, updater.is_supported(), self._update_changed_threadsafe)
        self.updater.info["auto"] = bool(self.cfg.get("update_check", True))
        self._update_job = None
        self.assistant = ai.Assistant(self._ai_changed_threadsafe, provider=self.cfg.get("ai_provider") or None,
                                      cat_voice=self.cfg.get("ai_cat_voice", True))
        self._ai_scan_t = -1e9
        self.chat_win = None

        self.critter = Critter(self, now, bounds=win32.work_area_for_point)
        self.build_menu()                             # native menu: fallback only (styled popup first)
        self.root.bind("<ButtonPress-1>", self.on_press)
        self.root.bind("<B1-Motion>", self.on_drag)
        self.root.bind("<ButtonRelease-1>", self.on_release)
        self.root.bind("<ButtonPress-3>", self.on_right_click)
        self.root.bind("<Double-Button-1>", self.on_double_click)
        self.tick()

    # ---------------------------------------------------------- lifecycle (main() only)
    def start(self):
        """Start the background parts once mainloop runs (a cross-thread wake needs a live loop)."""
        self.root.after(0, self._start_threads)

    def _start_threads(self):
        if self._started:
            return
        self._started = True
        scheduler.start(self)
        wake = scheduler.get(self).waker.wake
        self.input.stop()
        self.input = input_raw.start_input_source(self.cfg.get("input_backend", "poll"), wake)
        self._sync_labels()
        if self.input.failure:
            print("input: raw input unavailable, polling instead:", self.input.failure, file=sys.stderr)
        # The tray/watcher threads must not use the Waker: a cross-thread root.after blocks until the Tk
        # thread serves it, and the Tk thread is inside host.start() waiting for that same thread (a 2 s
        # deadlock that dropped the tray). Their events are pumped by poll() on every tick (<= 16.7 ms).
        host_wake = _no_wake
        self.tray = tray_mod.Tray(self, host_wake, self.head_icon, root=self.root, on_system=self.on_system_event)
        if not self.tray.start():                     # no tray (Explorer missing): app keeps running, and
            self.tray = None                          # a watcher still delivers display/activate events
            self.watcher = win32.DisplayWatcher(self._on_host_event, host_wake)
            if not self.watcher.start():
                self.watcher = None
        self._apply_hidden(time.time())
        self._update_job = self.root.after(UPDATE_FIRST_CHECK_MS, self._auto_update_check)
        self.root.after(CACHE_CLEAN_MS, self._clean_update_cache)
        if self.cfg.get("first_run"):
            self.set_settings(first_run=False)
            self.open_settings()

    def stop(self):
        """Idempotent teardown of everything start() created (also safe if start() never ran)."""
        if self._update_job is not None:
            try:
                self.root.after_cancel(self._update_job)
            except tk.TclError:
                pass
            self._update_job = None
        self.close_chat()
        self.assistant.cancel()                       # a reply in progress: its CLI process is killed
        if self.settings_win is not None:
            try:
                self.settings_win.close()
            except tk.TclError:
                pass
            self.settings_win = None
        ui_popup_menu.close_app_menu()
        if self.tray is not None:
            self.tray.stop()
            self.tray = None
        if self.watcher is not None:
            self.watcher.stop()
            self.watcher = None
        scheduler.stop(self)
        self.set_active(False)
        self.input.stop()

    # ---------------------------------------------------------- geometry
    def win_size(self):
        return int(RW * self.k), int(RH * self.k)

    def clamp_to_screen(self):
        w, h = self.win_size()
        self.x, self.y = win32.clamp_to_visible((self.x, self.y, w, h))

    def to_reel(self, sx, sy):
        return X0 + (sx - self.x) / self.k, Y0 + (sy - self.y) / self.k

    # ---------------------------------------------------------- menus
    def build_menu(self):
        return ui_menu.build_menu(self)

    def on_right_click(self, e):
        x, y = cursor_pos()
        if ui_popup_menu.show_app_menu(self.root, self, x, y, header_icon=self.head_icon(20)) is None:
            self.menu.tk_popup(x, y)                  # native fallback (decision 8)

    def apply(self):
        """Native fallback menu: read its Tk variables and apply like the settings window does."""
        self.set_settings(coat=self.v_coat.get(), size=self.v_size.get(), desk=self.v_desk.get(),
                          letters=self.v_letters.get(), green=self.v_green.get())

    def reset_pos(self):
        w, h = self.win_size()
        L, T, R, B = win32.work_area_for_point(self.x + w // 2, self.y + h // 2)   # the cat's own monitor
        self.x, self.y = R - w - 20, B - h
        self.last_sig = None
        self.save()

    def toggle_startup(self):
        self.v_startup.set(startup.set_enabled(self.v_startup.get()))

    def save(self):
        """Persist settings + position. Never raises (config.save_cfg returns False on failure)."""
        self.cfg.update(x=int(self.x), y=int(self.y))
        self.cfg.update(behaviour.persisted(self))
        ok = save_cfg(self.cfg)
        self.save_failed = not ok
        return ok

    def quit(self):
        try:
            if self._save_job is not None:
                self.root.after_cancel(self._save_job)
                self._save_job = None
            self.save()
        finally:
            self.stop()
            self.root.destroy()

    # ---------------------------------------------------------- AppController (contracts.py)
    def settings(self):
        return dict(self.cfg)

    def set_settings(self, **changes):
        """Validate, apply live (size keeps the desk anchored), save, notify subscribers."""
        old = dict(self.cfg)
        cx, by = self.x + self.win_size()[0] / 2, self.y + self.win_size()[1]
        self.cfg, _problems = config.validate_cfg({**self.cfg, **changes})
        if "paused" in changes:
            behaviour.set_paused(self, bool(self.cfg["paused"]), time.perf_counter(), self.cursor)
        self.cfg.update(behaviour.persisted(self))
        self._sync_labels()
        self.updater.info["auto"] = bool(self.cfg.get("update_check", True))
        self.assistant.set_cat_voice(self.cfg.get("ai_cat_voice", True))
        if self.cfg["size"] != old["size"]:
            self.k = SIZES[self.cfg["size"]]
            w, h = self.win_size()
            self.x, self.y = int(cx - w / 2), int(by - h)
            self.clamp_to_screen()
            self.root.after(0, self._chat_follow)
        self.last_sig = None                          # redraw now
        self._sync_menu_vars()
        if set(changes) <= {"nap_after"}:
            self._save_soon()                         # slider drags: one save after it settles
        else:
            self.save()
        if self.tray is not None:
            if self.cfg["coat"] != old["coat"]:
                self.tray.set_icon()
            else:
                self.tray.refresh_tip()
        self._notify()

    def _save_soon(self, delay_ms=SAVE_DEBOUNCE_MS):
        if self._save_job is not None:
            try:
                self.root.after_cancel(self._save_job)
            except tk.TclError:
                pass
        self._save_job = self.root.after(delay_ms, self._save_now)

    def _save_now(self):
        self._save_job = None
        self.save()

    def _sync_labels(self):
        """Letters leave the input source only when shown: letters on, not paused, not hidden."""
        self.input.labels_enabled = bool(self.cfg["letters"]) and not self.paused and self._shown

    def has_tray(self):
        return self.tray is not None

    def last_save_ok(self):
        return not self.save_failed

    # ---------------------------------------------------------- updates (updater.py)
    def update_info(self):
        return self.updater.snapshot()

    def check_updates_now(self):
        self.updater.check()

    def install_update(self):
        self.updater.install()

    def _clean_update_cache(self):
        if self.updater.snapshot()["state"] in ("downloading", "installing"):
            return                                        # an update is under way right now
        try:
            updater.clean_cache()
        except Exception as ex:
            print("update cache cleanup:", type(ex).__name__, file=sys.stderr)

    def _auto_update_check(self):
        """Hourly: run the daily automatic check when it is due (and the user hasn't turned it off)."""
        self._update_job = self.root.after(UPDATE_POLL_MS, self._auto_update_check)
        if self.updater.due(self.cfg.get("update_last_check"), self.cfg.get("update_check", True)):
            self.updater.check()

    def _update_changed_threadsafe(self):
        self.call_soon(self._update_changed)                # worker thread -> Tk thread

    def _update_changed(self):
        info = self.updater.snapshot()
        info_state = info["state"]
        if info_state in ("none", "available") and info.get("checked_at"):
            self.cfg["update_last_check"] = info["checked_at"]
            self._save_soon()
        if info_state == "available" and info["latest"] and self.cfg.get("update_notified") != info["latest"]:
            self.cfg["update_notified"] = info["latest"]
            self._save_soon()
            host = getattr(self.tray, "host", None)
            if host is not None:
                host.notify("Desk Cat %s is available" % info["latest"],
                            "Click here to see what's new and update in one click.", self.head_icon(64))
        if info_state == "installing":
            if self.updater.launch():                       # installer waits for us to exit, then restarts us
                self.root.after(200, self.quit)
                return
        if self.tray is not None:
            self.tray.refresh_tip()
        self._notify()

    # ---------------------------------------------------------- AI chat (ai.py, ui_chat.py)
    def ai_info(self):
        return self.assistant.snapshot()

    def ai_rescan(self):
        self._ai_scan_t = time.perf_counter()
        self.assistant.scan()

    def ai_page_opened(self):
        if time.perf_counter() - self._ai_scan_t >= AI_RESCAN_S:
            self.ai_rescan()

    def ai_connect(self, pid):
        if not self.assistant.connect(pid):
            return False
        self.set_settings(ai_provider=pid or "")
        return True

    def ai_action(self, pid):
        """The button on a provider row: Connect / Sign in / Open it / Get it (decided by its status)."""
        st = self.assistant.status(pid)
        if st == ai.READY:
            return self.ai_connect(pid)
        if st == ai.SIGNIN:
            return self.assistant.sign_in(pid)
        if st == ai.NOT_RUNNING:
            ok = self.assistant.open_app(pid)
            if ok:
                self.root.after(6000, self.ai_rescan)            # give its server a moment to start
            return ok
        if st == ai.MISSING and pid in ai.BY_ID:
            try:
                os.startfile(ai.BY_ID[pid]["url"])                # the download page, in the user's browser
                return True
            except OSError:
                return False
        return False

    def ai_send(self, text):
        return self.assistant.send(text)

    def ai_new_chat(self):
        self.assistant.new_chat()

    def _ai_changed_threadsafe(self):
        self.call_soon(self._notify)                         # worker thread -> Tk thread

    def chat_anchor(self):
        """(head x, cat top, cat bottom) in screen px: where the chat window's tail points."""
        w, h = self.win_size()
        return self.x + (HEAD[0] - X0) * self.k, self.y, self.y + h

    def open_chat(self):
        if self.is_hidden():
            self.unhide()
        w = self.chat_win
        if w is None or not w.alive:
            w = self.chat_win = ui_chat.ChatWindow(self.root, self, anchor=self.chat_anchor,
                                                   on_close=self._chat_closed)
        w.show()
        if not self.assistant.scanned:
            self.ai_rescan()

    def close_chat(self):
        w, self.chat_win = self.chat_win, None
        if w is not None:
            try:
                w.close()
            except tk.TclError:
                pass

    def _chat_closed(self):
        self.chat_win = None

    def _chat_follow(self):
        if self.chat_win is not None and self.chat_win.alive:
            self.chat_win.reposition()

    def subscribe(self, fn):
        self._subs.append(fn)

        def unsubscribe():
            if fn in self._subs:
                self._subs.remove(fn)
        return unsubscribe

    def _notify(self):
        snap = dict(self.cfg)
        for fn in list(self._subs):
            try:
                fn(snap)
            except Exception as ex:                       # a broken subscriber never breaks the app
                print("settings subscriber error:", type(ex).__name__, file=sys.stderr)

    def startup_enabled(self):
        return startup.is_enabled()

    def set_startup(self, on):
        """Non-blocking: PowerShell runs on a worker thread; subscribers are told when it is done."""
        def done(ok, err):
            self.call_soon(self._startup_done)
        startup.set_enabled_async(bool(on), done=done)
        return bool(on)

    def _startup_done(self):
        self._sync_menu_vars()
        self._notify()

    def reset_position(self):
        self.reset_pos()

    def preview(self, coat, desk, size="Normal", mouse=True):
        if mouse:
            return previews.render_preview(coat, desk, size)
        return previews.coat_tile(coat, desk, 128)

    def head_icon(self, px):
        return previews.tray_icon(self.cfg["coat"], px)

    def hide_for(self, seconds):
        self.close_chat()
        if seconds is None and self.tray is None:
            seconds = 3600.0                              # no tray icon to show it again: timed hide
        behaviour.hide_for(self, seconds, time.time())
        self._apply_hidden(time.time())
        self.save()
        self._after_visibility_change()

    def unhide(self):
        behaviour.unhide(self, time.perf_counter(), cursor_pos())   # also resyncs the input source
        self._apply_hidden(time.time())
        self.save()
        self._after_visibility_change()

    def is_hidden(self):
        return behaviour.is_hidden(self, time.time())

    def set_paused(self, on):
        self.set_settings(paused=bool(on))                 # behaviour.set_paused resyncs input on resume
        if self.tray is not None:
            self.tray.refresh_tip()

    def is_paused(self):
        return bool(self.paused)

    def open_settings(self, page=None):
        if self.is_hidden():
            self.unhide()
        w = self.settings_win
        if w is None or not w.alive:
            w = self.settings_win = ui_settings.SettingsWindow(self.root, self, on_close=self._settings_closed,
                                                                head_icon=self.head_icon)
        w.show(page)
        hwnd = getattr(w, "hwnd", None)
        if hwnd and not getattr(w, "_app_id_set", False):
            # Store Python is a packaged app: without a per-window app ID the taskbar shows Python's logo.
            win32.set_window_app_id(hwnd, icon_path=paths.resource_path("assets/desk_cat.ico"),
                                    relaunch_command=startup.relaunch_command())
            w._app_id_set = True

    def _settings_closed(self):
        self.settings_win = None

    def call_soon(self, fn):
        """Thread-safe: run fn on the Tk thread soon."""
        try:
            self.root.after(0, fn)
        except (RuntimeError, tk.TclError):
            pass                                          # app shutting down

    # ---------------------------------------------------------- hide / system events
    def _apply_hidden(self, wall):
        """Show or hide both windows to match behaviour's hidden state."""
        hidden = behaviour.is_hidden(self, wall)
        if hidden == (not self._shown):
            return
        self._shown = not hidden
        for hwnd in (self.hwnd, self.critter.hwnd):
            win32.show_window(hwnd, not hidden)
        self._sync_labels()
        if not hidden:
            self.last_sig = None
            self.critter.sig = self.critter.shown = None
            self.last_topmost = 0.0

    def _after_visibility_change(self):
        if self.tray is not None:
            self.tray.refresh_tip()
        self._notify()

    def _check_hide_expiry(self, now):
        if self._shown or now - self._last_hide_check < HIDE_CHECK_S:
            return
        self._last_hide_check = now
        wall = time.time()
        if behaviour.hide_expired(self, wall):
            self.unhide()

    def _pump_host_events(self):
        """Tray/watcher events run here on the Tk thread; a failing handler never costs a frame."""
        src = self.tray if self.tray is not None else self.watcher
        if src is None:
            return
        try:
            src.pump()
        except Exception as ex:
            print("host event error:", type(ex).__name__, file=sys.stderr)

    def _on_host_event(self, ev):
        """DisplayWatcher events (the tray routes its own): second launch -> settings; display changes."""
        if ev.kind == "activate":
            self.open_settings()
        elif ev.kind == "balloon_click":
            self.open_settings("updates")
        else:
            self.on_system_event(ev.kind, ev.x, ev.y)

    def on_system_event(self, kind, x, y):
        if kind in ("lock", "display_off"):
            self._dark.add(kind)                          # screen locked / display off: renderer sleeps
        elif kind in ("unlock", "display_on"):
            self._dark.discard("lock" if kind == "unlock" else "display_off")
            if not self._dark:
                self.last_sig = None                      # repaint when visible again
                self.critter.sig = self.critter.shown = None
        elif kind in ("display", "workarea"):
            self.clamp_to_screen()                        # not saved: the position returns with the monitor
            self.last_sig = None
            self._chat_follow()
        elif kind == "endsession":
            self.save()

    def _sync_menu_vars(self):
        """Keep the native fallback menu's check marks in step with cfg."""
        for var, key in ((self.v_coat, "coat"), (self.v_size, "size"), (self.v_desk, "desk"),
                         (self.v_letters, "letters"), (self.v_green, "green")):
            var.set(self.cfg[key])
        self.v_startup.set(startup.is_enabled())

    # ---------------------------------------------------------- mouse on the cat
    def on_press(self, e):
        self.last_topmost = 0.0                     # clicking raised the cat over the mouse: restack next tick
        mx, my = cursor_pos()
        self.drag = (mx - self.x, my - self.y, mx, my, False)

    def on_drag(self, e):
        if not self.drag:
            return
        ox, oy, sx, sy, moved = self.drag
        mx, my = cursor_pos()
        if moved or abs(mx - sx) + abs(my - sy) > 4:
            self.x, self.y = mx - ox, my - oy
            self.drag = (ox, oy, sx, sy, True)
            win32.user32.SetWindowPos(self.hwnd, HWND_TOPMOST, int(self.x), int(self.y), 0, 0, 0x0001 | 0x0010)

    def on_release(self, e):
        try:
            if self.drag and not self.drag[4]:                     # plain click = a little pet
                behaviour.cat_clicked(self, time.perf_counter())
            elif self.drag:
                self.clamp_to_screen()
                self.save()
                self._chat_follow()
        finally:
            self.drag = None                                       # never leave a drag stuck (renderer awake)

    def on_double_click(self, e):
        """Double-click the cat: open the chat (or close it if it is open). The first click still petted it."""
        self.drag = None
        if self.chat_win is not None and self.chat_win.alive:
            self.close_chat()
        else:
            self.open_chat()

    def spawn_heart(self, now):
        return behaviour.spawn_heart(self, now)

    # ---------------------------------------------------------- input (input_poll.py / input_raw.py)
    def poll(self, now):
        """Bench seam (name kept): tray events, timed-hide expiry, then drain the input source and apply
        its events (behaviour.step; it ignores reactions while paused or hidden)."""
        self._pump_host_events()
        self._check_hide_expiry(now)
        out = behaviour.step(self, now, self.input.drain(now, self.cursor), self.cursor)
        a = getattr(self, "assistant", None)
        if a is not None and a.state == "thinking":
            behaviour.ai_typing(self, now)                  # the cat types while the AI writes its answer
        return out

    # ---------------------------------------------------------- state -> picture (behaviour.py, render.py)
    def state(self, now):
        return behaviour.state(self, now)

    def wag(self, now, idle):
        return behaviour.wag(self, now, idle)

    def signature(self, S):
        return rendering.signature(self, S)

    def cached(self, key, build, limit=96):
        return rendering.cached(self, key, build, limit)

    def build_body(self, img, c, coat_key, hx, hy):
        return rendering.build_body(self, img, c, coat_key, hx, hy)

    def build_keyboard(self, img, c, desk):
        return rendering.build_keyboard(self, img, c, desk)

    def render(self, S, now):
        return rendering.render(self, S, now)

    # ---------------------------------------------------------- loop (behaviour.py, scheduler.py)
    def animating(self, now):
        if self._dark:
            return False                                  # locked / display off: nothing to show
        return behaviour.animating(self, now, time.time())

    def set_active(self, on):
        return scheduler.set_active(self, on)

    def draw_frame(self, now):
        if self._dark:
            return False                                  # nothing pushed, so the renderer can sleep
        return scheduler.draw_frame(self, now)

    def tick(self):
        return scheduler.tick(self)
