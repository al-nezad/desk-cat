# Desk Cat — project brief (v1.1)

A Windows desktop pet. A small cartoon cat sits on a little keyboard, always on top of other windows,
with a transparent background, and reacts to the user's real input:

- **Keyboard:** every key press makes the cat tap a paw (left/right alternate). Letters and digits pop up
  as small keycaps above the paws (at most 4 fully visible; a 5th pushes the oldest out with a short fade).
- **Mouse:** a small grey *animal* mouse runs after the cursor while the user moves the real mouse. About
  1.4 s after the user stops, it runs home (left of the keyboard) and sits facing the viewer (blinks, sniffs,
  twitches its ears). A click makes it hop. It stays inside the monitor's work area and never overshoots
  home. **Only real key presses make the cat type** — clicks, the wheel and pushing the cursor against a
  screen edge do not.
- **Petting:** wiggling the cursor over the cat's head, or a plain click on the cat → happy closed eyes,
  head wiggle, floating hearts.
- **AI chat:** double-click the cat → a chat window (`ui_chat.py`, 380×372 logical px, separate topmost window
  with a click-through speech-bubble tail; the cat never resizes) above the cat's head, or below it near the top
  of the screen; it follows the cat after a drag. Answers come from an AI app already installed, connected in
  Settings → AI (`ai.py`): Claude Code (`claude.exe -p --restricted --tools "" --strict-mcp-config
  --setting-sources "" --no-session-persistence`, user text on stdin only, empty temp cwd, no shell) or a local
  OpenAI-compatible server on 127.0.0.1 (Ollama 11434, LM Studio 1234, Jan 1337). `find_claude` checks PATH, the npm
  shim's `claude.exe`, `~\.local\bin`, `%APPDATA%\npm` and `%LOCALAPPDATA%\Packages\*\LocalCache\Roaming\npm` (an
  `npm i -g` from the Claude desktop app's terminal lands there, invisible elsewhere). Gemini CLI and Codex CLI are
  detected but shown "not supported yet": neither documents a way to switch off every tool. While the AI writes,
  the cat taps its paws (no letters; not while paused/hidden). Chats live in memory only (New chat / quit clears).
- **Napping:** after `nap_after` seconds (15–300, default 45) without input the cat sleeps (closed eyes,
  head bob, z's). Any input wakes it. Transitions (idle, nap, petting, look) are smoothed, no jumps.
- **Privacy:** in a native Win32 password edit (`ES_PASSWORD`) the eyes narrow and no letters are shown —
  checked at every key press. Letters exist only as A–Z/0–9 labels for < 1 s; nothing is logged, stored
  or sent. Network code: `deskcat/updater.py` (GitHub releases API once a day if enabled, and the installer
  download on "Update now"; HTTPS to GitHub hosts only; sha256 from the release asset verified) and
  `deskcat/ai.py` (only http://127.0.0.1 for local models, no proxy; Claude Code does its own networking). Only
  text the user types into the chat window is sent, and only to the AI they connected.
- **Settings window** (tray left-click, popup "Open settings…", or launching the app a second time):
  Look (8 coats with live previews, size Mini/Small/Normal/Big, 4 desk colours), Behaviour (key letters,
  green screen, Start with Windows, Pause reactions, nap slider), AI (detected AI apps: Connect / Sign in /
  Open it / Get it, Rescan, "Answer like a cat"), Updates, About. Borderless custom title bar,
  Windows 11 rounded corners, Nunito font, Hugeicons sidebar.
- **Tray icon** (cat head in the current coat) and a **styled right-click popup** (on the cat or the tray):
  Open settings…, Hide cat / Show cat, Pause reactions, Move to bottom-right, Quit.
- **Updates:** Settings → Updates (orange "!" when a new version exists, tray notification once per
  version): Update now downloads `DeskCat-Setup.exe` into `%LOCALAPPDATA%\DeskCat\cache`, verifies its sha256 and
  starts it directly (no shell) with `/DESKCATWAIT` (setup waits up to 30 s for the cat's mutex) and
  `/LOG=<cache>\DeskCat-update.log`; the cat quits, setup overwrites the program in place and restarts the cat, which
  deletes the cached installer 30 s after start (also old `%TEMP%\DeskCat-Setup-*.exe`). v1.1.2/v1.1.3 could not
  start the installer (cmd.exe quoting), so users on those versions must install once by hand. The restarted cat
  must not inherit the old cat's PyInstaller variables (`_PYI_*`: same exe path ⇒ its bootloader reuses the old,
  deleted `_MEI` folder ⇒ "Failed to load Python DLL"): `installer.iss` sets `PYINSTALLER_RESET_ENVIRONMENT=1` in
  `InitializeSetup`, and `ai._subprocess_env()` (used by `ai.popen`, which the updater uses) strips `_PYI_*` and
  sets it too. Verified end to end on this PC: 1.1.5 → 1.1.6 → 1.1.7 → 1.1.8 from the app. Source checkouts see
  the news but update with git. Release notes come from `RELEASE_NOTES.md`; the "What's new" box joins
  hard-wrapped lines into paragraphs (`ui_widgets.unwrap`).
- **Hide / pause:** "Hide cat for 1 hour" (persisted wall-clock deadline), "Hide cat" from the popup
  (until shown; without a tray icon it becomes a 1-hour hide), "Pause reactions" (persisted; the cat
  still naps; drag, popup and click-to-pet still work).
- The renderer sleeps while the session is locked or the display is off.

## Run
- Source: `pythonw desk_cat.pyw` (or `Start Desk Cat.bat`); `python desk_cat.pyw` shows errors.
  Needs Windows 10/11, Python 3.13, `pillow` (13.0.0). Only `ctypes` for Win32 — no pywin32/pynput/numpy.
- Release: `DeskCat-Setup.exe` (Inno Setup, `packaging/installer.iss`: per-user install to
  `%LOCALAPPDATA%\Programs\Desk Cat`, Start menu entry, optional desktop/startup shortcuts, uninstaller) or the
  portable `DeskCat-<version>-windows-x64.exe`. The README's download button links to
  `releases/latest/download/DeskCat-Setup.exe`, so the installer name must stay constant. Unsigned → SmartScreen warns once.
- Tests: `python tests/run_all.py` (stdlib unittest; headless: no visible window, no input injection,
  settings isolated in a temp APPDATA). CI runs the same suite before every build.

## Layout
| Path | Role |
|---|---|
| `desk_cat.pyw` | Entry point (never renamed: users' Startup shortcuts point at it). Single instance (`DeskCat.SingleInstance` mutex); a second launch signals the running copy to open its settings. Re-exports names the dev/bench tools use. |
| `catart.py` | Drawing primitives from the promo reel: `Ctx`, `COATS`, `DESKS`, `rim()`, silhouette, eyes, paws, keycaps, z's, hearts. |
| `deskcat/app.py` | `DeskCat`: wiring, the bench facade (`state/render/poll/tick/draw_frame/...` looked up at call time), `start()/stop()`, and `contracts.AppController` for the UI. |
| `deskcat/contracts.py` | Shared types: `InputEvent`, `InputSource`, `AppController`, `FrameState`. |
| `deskcat/win32.py` | All ctypes declarations; `LayeredWindow`; monitors/DPI/work area; `HostWindow`/`TrayHost`/`DisplayWatcher` (own thread + message loop; lock/display/theme/display-change events); single-instance helpers; `show_window`, `reassert_topmost`. |
| `deskcat/input_poll.py` | `PollInputSource` (default backend): `GetLastInputInfo`-gated key scan; quick presses only from `GetAsyncKeyState` bit 0; moves from a 2 px threshold; clicks/wheel → activity. |
| `deskcat/input_raw.py` | `RawKeyboardSource`: Raw Input keyboard on its own thread + message-only window (`RIDEV_INPUTSINK`), repeat suppression, falls back to polling. Setting `input_backend: "raw"`. |
| `deskcat/privacy.py` | Label whitelist (A–Z/0–9), redaction, `password_focused()`. |
| `deskcat/behaviour.py` | Pure cat behaviour: event → state (`step`), frame state, smoothing (`_Tween`), hearts, nap, pause/hide. |
| `deskcat/critter.py` | The animal mouse: critically damped chase, monitor bounds, home, hop, its click-through window. |
| `deskcat/render.py`, `mouse_art.py` | Cat rendering (pure core `render_cat`, cached body/keyboard layers, Pillow allocator tuning) and the mouse sprites (`render_mouse`). |
| `deskcat/previews.py`, `uiicons.py` | Settings previews, coat tiles, tray icons (own caches); Pillow-only Hugeicons rasteriser. |
| `deskcat/scheduler.py`, `frame_timer.py`, `timing.py` | Fixed 60 fps deadlines; `Waker` (one coalesced cross-thread wake, one tick chain); high-resolution waitable timer (fallback: `after()` + `timeBeginPeriod`); renderer sleeps when nothing animates; frame errors advance the deadline and log type+file:line only. |
| `deskcat/ui_*.py`, `tray.py`, `assets/` | Settings window, Pillow-drawn widgets, theme, styled popup, tray wrapper; Nunito (OFL) and Hugeicons (MIT) licences in `assets/`. `ui_menu.py` = native fallback menu. |
| `deskcat/ai.py`, `deskcat/ui_chat.py` | AI chat: provider detection (`detect_one`), `Assistant` (scan, connect, send on a worker thread, cancel), the chat window and its placement (`place`). |
| `deskcat/config.py` | Settings schema v2: validation per key (bad values → defaults, never crash), BOM tolerant, corrupt file kept as `.bad-*`, atomic save with retry, stale temp cleanup. |
| `deskcat/startup.py`, `paths.py` | Start-with-Windows shortcut (known-folder path, full System32 PowerShell, async); resource paths (`sys._MEIPASS`). |
| `tests/` | 517 unit/integration tests incl. golden-frame manifest (308 frames), v1.0.2 behaviour traces. |
| `.github/workflows/` | `release.yml` (push to `main` → tests → exe/dmg/deb → GitHub release), `tests.yml` (dev branches). |

Threading rules: only the Tk thread touches tkinter. Background threads (frame timer, raw input) wake it
only through `scheduler.Waker.wake` (cross-thread `root.after`). Never call tkinter from a ctypes WNDPROC
on the Tk thread (crashes the process). Tray/watcher threads queue events that `poll()` pumps each tick
(they must not use the Waker: it blocks until the Tk thread serves it).

Coordinates: cat geometry is authored in the reel's 1080×1920 space; the window shows the crop
`X0, Y0, RW, RH = 150, 640, 810, 840` scaled by `k` (`SIZES = Big 0.35, Normal 0.24, Small 0.18, Mini
0.13`), supersampled `SS = 3`. The keyboard faces the cat (space bar at the top edge, under the paws).

Settings: `%APPDATA%\DeskCat\settings.json` (Microsoft Store Python virtualizes this under
`%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.3.13_qbz5n2kfra8p0\LocalCache\Roaming\DeskCat\`;
the exe uses the real `%APPDATA%`). Keys: coat, size, desk, letters, green, x, y, nap_after, paused,
hidden_until, input_backend (`poll` default | `raw`), first_run, update_check, update_last_check,
update_notified, update_skipped, ai_provider (`""` | an `ai.PROVIDER_IDS` id), ai_cat_voice, schema.

## Build and release
- `VERSION` holds `MAJOR.MINOR` (`1.1`); every push to `main` publishes `v<MAJOR.MINOR>.<n>` (n = last tag
  in the series + 1). CI: compile check, `tests/run_all.py`, stamps `deskcat/_version.py`, PyInstaller
  (`--add-data assets`, `--icon assets/desk_cat.ico`), smoke test (cat window must reach full size; prints the
  exe manifest / DPI awareness), Inno Setup installer + `packaging/test_installer.py` (silent install, check
  shortcuts and the Apps entry; then the in-app update path: a helper holds the `DeskCat.SingleInstance` mutex for
  5 s while `updater.launch_installer` runs the setup from the cache folder, which must wait, reinstall the deleted
  program, log "DeskCat: waited" and leave the cache empty after `clean_cache`; then a frozen one-file launcher
  copied to the installed `DeskCat.exe` path starts the setup and quits, and the restarted cat must run with 2
  processes, i.e. no "Failed to load Python DLL"; silent uninstall), then the
  release. Only the release job has a write token. A push to `main` publishes to every installed cat (they update
  themselves), so push only when a release is intended; a failing build publishes nothing.
- Inno Setup keeps the source file's timestamp on installed files: check "was it written" by deleting it first,
  never by comparing modification times.
- macOS `.dmg` / Linux `.deb` are built but do not run (Windows-only APIs).

## Measured (2026-12-04, this PC, Normal size; see the dev benchmark record for method)
| | v1.0.2 | v1.1 |
|---|---|---|
| Render deadlines (loopcheck) | 59.8 fps, sd 2.00 ms | 60.0 fps, sd 0.80 ms |
| First key after renderer sleep, max | 25.1 ms | 12.8 ms |
| Typing+chase extra taps (3 runs ×2) | 0–4 per run | 0 |
| Typing+chase key latency p95 | 16–138 ms | 15–16 ms |
| Idle CPU, isolated in-process (idleprof) | 8.4 % | 8.5 % (old timer) / 9.5 % (high-res timer) |
| Active CPU, bench2 (noisy machine) | 20–23 % | 19–24 % |
| Memory: private / working set / threads | 21.4 MB / 38.9 MB / 5 | 25.8 MB / 43.9 MB / 9 |

## Testing on this PC (Claude desktop)
- Shells started by the Claude desktop app run in its MSIX package container: new folders under
  `%LOCALAPPDATA%`/`%APPDATA%` (e.g. `DeskCat\cache`) and HKCU writes (the installer's Uninstall key) land in Claude's
  private copy, not the real ones. Existing folders (`Programs\Desk Cat`, Start menu, Startup) are written for real.
- Processes started from those shells (even via `explorer.exe <path>`) can be killed when the command ends.
- To install, launch or inspect for real, use `Invoke-CimMethod Win32_Process -MethodName Create` with full paths
  (no env-var expansion) and write any output to a file under `C:\PC` (not virtualized).
- Microsoft Store Python has its own container: it can't see `%APPDATA%\npm` (Claude Code), and processes it
  launches inherit that view. Test the AI chat in a PyInstaller build launched from PowerShell or WMI.
- Live UI tests that click must first bring the target window to the front: a window behind another app takes
  the clicks into that app.

## Known limitations
- Password detection sees native Win32 edits only (not browsers/Electron/UWP); turn off key letters when sharing.
- Raw Input is built in but off by default (`input_backend: "poll"`): it passed injected-key live tests but
  has not been tried with a real hardware keyboard session by the user. Keys typed in elevated (admin)
  windows may not be seen by either backend.
- The high-resolution frame timer costs about +1 point of idle CPU in exchange for steadier frame pacing.
- Opening the settings window costs ~40–55 ms once (a ~3-frame hitch of the cat).
- Mixed-DPI multi-monitor setups are untested on real hardware.
- AI chat: Claude Code was tested live (2026-12-06, CLI 2.1.310, built exe): replies in ~3 s, history works, and
  asked to run whoami / read / write files it could not (init event: no tools, no MCP servers; no tool_use or
  hook events). Ollama / LM Studio / Jan are tested only against a fake OpenAI-compatible server. Emoji in
  replies are dropped for display and arrows become `->` / `>` (Nunito has neither; Copy keeps the original).
- `frame_timer` robustness test (`test_throwing_frame_still_advances_deadline`) can fail once under heavy load
  (e.g. PyInstaller builds running); it passes on rerun.
  Microsoft Store Python cannot see `%APPDATA%\npm` (its AppData is virtualized), so from source Claude Code is
  found only if `claude.exe` is on PATH; the installed exe sees it normally.
