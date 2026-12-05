"""Shared types between modules (lead-owned; change only through the lead).

Phase 3 interfaces: input backends produce InputEvent; UI and tray talk to the app only through
AppController; renderers consume FrameState."""
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional, Protocol, Tuple, TypedDict


class FrameState(TypedDict):
    coat: str
    desk: str
    head: tuple
    look: Optional[tuple]
    eyes: str               # "open" | "blink" | "slit" | "happy" | "closed"
    lp: float
    rp: float
    pops: list              # (age, label, paw)
    zs: list                # (phase, index)
    hearts: list            # (phase, x)
    click: Optional[float]
    wag: float


@dataclass(frozen=True, slots=True)
class InputEvent:
    kind: str                                   # "key_down" | "activity" | "button_down" | "move" | "password"
    t: float
    label: Optional[str] = field(default=None, repr=False)   # "A".."Z", "0".."9" only; never printed/logged
    pos: Optional[Tuple[int, int]] = None
    button: int = 0
    on: bool = False                            # for "password": focused field is a password box
    guessed: bool = False                       # key inferred (press+release between polls), not observed


class InputSource(Protocol):
    labels_enabled: bool                                       # "Show key letters"; False: no labels at all
    active_backend: str                                        # read-only: "raw" | "poll"
    failure: Optional[str]                                     # read-only: why raw input fell back, else None

    def start(self, wake: Callable[[], None]) -> bool: ...     # False: unavailable, use the fallback
    def drain(self, now: float, cursor: Tuple[int, int]) -> list: ...   # -> list[InputEvent]
    def resync(self, now: float, cursor: Tuple[int, int]) -> None: ...  # resume/unhide: forget held keys
    def stop(self) -> None: ...


class AppController(Protocol):
    """The only surface the settings window, popup menu and tray may call (Tk thread only,
    except call_soon which is thread-safe)."""
    def settings(self) -> Mapping[str, Any]: ...
    def set_settings(self, **changes: Any) -> None: ...
    def subscribe(self, fn: Callable[[Mapping[str, Any]], None]) -> Callable[[], None]: ...  # -> unsubscribe
    def startup_enabled(self) -> bool: ...
    def set_startup(self, on: bool) -> bool: ...
    def reset_position(self) -> None: ...
    def preview(self, coat: str, desk: str, size: str = "Normal", mouse: bool = True) -> Any: ...  # PIL.Image
    def hide_for(self, seconds: Optional[float]) -> None: ...                # None = until shown
    def unhide(self) -> None: ...
    def is_hidden(self) -> bool: ...                                         # incl. untimed tray hide
    def set_paused(self, on: bool) -> None: ...
    def is_paused(self) -> bool: ...
    def open_settings(self, page: Optional[str] = None) -> None: ...          # page: 'look'|'behaviour'|'ai'|'updates'|'about'
    def call_soon(self, fn: Callable[[], None]) -> None: ...
    # ---- updates (deskcat/updater.py). Subscribers are notified whenever update_info() changes.
    def update_info(self) -> Mapping[str, Any]: ...
    #   keys: state ("idle"|"checking"|"none"|"available"|"downloading"|"installing"|"error"),
    #         current (str), latest (str|None), notes (str), size (int bytes), progress (0..1),
    #         error (str|None), checked_at (epoch|None), supported (bool: False when running from source),
    #         auto (bool: daily automatic check on)
    def check_updates_now(self) -> None: ...                 # background check; never blocks the Tk thread
    def install_update(self) -> None: ...                    # download, verify sha256, run installer, quit
    # ---- AI chat (deskcat/ai.py). Subscribers are notified whenever ai_info() changes.
    def ai_info(self) -> Mapping[str, Any]: ...
    #   keys: scan ("idle"|"scanning"), scanned (bool), providers [dict(id, name, kind, icon, status, detail, model,
    #         path, blurb, url)], connected (id|None), connected_name, state ("idle"|"thinking"),
    #         messages [dict(role "user"|"assistant", text, error)], cat_voice (bool)
    #   provider status: "ready"|"signin"|"not_running"|"no_model"|"unsupported"|"missing"
    def ai_rescan(self) -> None: ...                         # background detection
    def ai_page_opened(self) -> None: ...                    # Settings → AI shown: rescan if not done lately
    def ai_action(self, provider: str) -> bool: ...          # Connect / Sign in / Open it / Get it, by status
    def ai_connect(self, provider: Optional[str]) -> bool: ...
    def ai_send(self, text: str) -> bool: ...                # False: empty, busy or nothing connected
    def ai_new_chat(self) -> None: ...
    def open_chat(self) -> None: ...
    def has_tray(self) -> bool: ...                                          # False: no way to 'Show cat'
    def last_save_ok(self) -> bool: ...                                      # False: changes not on disk
    def quit(self) -> None: ...
