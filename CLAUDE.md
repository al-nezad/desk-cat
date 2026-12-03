# Desk Cat — project brief

A Windows desktop pet. A small cartoon black cat sits on a little keyboard, always on top of
other windows, with a transparent background. It reacts to the user's real input:

- **Keyboard:** every key press makes the cat tap a paw (left and right alternate). Letters and
  digits pop up as small keycaps above the paws.
- **Mouse:** a small grey *animal* mouse (not a computer mouse) runs after the cursor while the
  user moves the real mouse. About 1.4 s after the user stops, it runs back home, just left of
  the keyboard, and sits facing the viewer (blinking, sniffing, twitching its ears). A mouse
  click makes it hop. The cat only types; its eyes follow the little mouse.
- **Petting:** wiggling the cursor over the cat's head, or a plain click on the cat, makes it
  close its eyes happily, wiggle its head and float hearts.
- **Napping:** after `nap_after` seconds (default 45) with no input, the cat sleeps: closed eyes,
  head bob, floating "z". Any input wakes it.
- **Privacy:** when the focused control is a native Win32 password edit (`ES_PASSWORD`), the cat
  narrows its eyes to slits and no keycap letters are shown.

The visual style comes from a 28 s promo reel made earlier in the same session
(`C:\PC\cat_reel\cat_reel.py` → `reel.mp4`, drawn with Pillow and encoded with FFmpeg). The app
reuses that drawing code.

## Files

| File | Role |
|---|---|
| `desk_cat.pyw` | The app (867 lines). Win32 layered windows, input polling, state machine, rendering, the animal mouse, menu and settings. |
| `catart.py` | Drawing primitives trimmed from the reel renderer (`cat_reel.py`): `Ctx`, `COATS`/`coat`, `DESKS`, `silhouette`, `draw_eye`, `draw_paws`, `draw_keypops`, `draw_extras`, `bezier`, `font` and small easing helpers. The reel-only code (scenes, titles, audio, background) and its numpy import were removed. |
| `Start Desk Cat.bat` | Launcher: `start "" pythonw "%~dp0desk_cat.pyw"` (no console window). |
| `VERSION` | Release series as `MAJOR.MINOR` (e.g. `1.0`). The patch number comes from git tags. |
| `.github/workflows/release.yml` | CI: builds the Windows `.exe`, macOS `.dmg` and Linux `.deb` and publishes a GitHub release. |
| `packaging/next_version.py` | Prints the next version: highest `vMAJOR.MINOR.N` tag + 1 (or `.0`). |
| `packaging/smoke_test_windows.py` | CI check: the exe must show a layered + toolwindow + topmost window within 30 s and stay up. |
| `packaging/build_deb.sh` | Wraps the Linux PyInstaller binary into a `.deb` (`/opt/desk-cat`, `/usr/bin/desk-cat`, `.desktop`). |
| `.gitattributes` | `* -text`: no line-ending conversion, so the app sources stay byte-identical to the checkpoint. |

Dependencies: Windows 10/11, Python 3 (currently the Microsoft Store Python 3.13) and `pillow`.
Uses only `ctypes` for Win32; no pywin32, no pynput, no numpy.

Run: double-click `Start Desk Cat.bat`, or `pythonw desk_cat.pyw`. Use `python desk_cat.pyw` to
see stderr (per-frame exceptions are caught and printed so the pet never dies). Or download
`DeskCat-<version>-windows-x64.exe` from the GitHub releases (no Python needed).

Repository: https://github.com/al-nezad/desk-cat (public).

Stable baseline: `C:\PC\desk_cat_checkpoint_2026-12-03_optimised\` (read-only, with
`BENCHMARKS.md` and `MANIFEST.sha256`). Original pre-optimisation source:
`C:\PC\desk_cat_backup_original\`. Dev tools, golden reference frames and the next-phase proposal
(`PROPOSAL_next_phase.md`): `C:\PC\desk_cat_dev\`. This `CLAUDE.md` was updated after the
checkpoint (build/release section), so it differs from the checkpoint copy; the app sources do not.

## Build and release (GitHub Actions)
- **Trigger:** every push to `main` (also runnable by hand: Actions → "Build and release" → Run
  workflow). Runs are serialized (`concurrency: release`), so versions never collide.
- **Version:** `VERSION` holds `MAJOR.MINOR`; the release is `v<MAJOR.MINOR>.<patch>`, where patch is
  the highest existing tag in that series + 1 (first one `.0`). Nothing is committed back, so local
  clones never diverge. To start a new series, edit `VERSION` (e.g. `1.1`) and push.
- **Jobs:** `version` → `windows`, `macos`, `linux` in parallel → `release` (only if all three
  succeed, so a failed build never leaves an empty tag). Pins: Python 3.13, Pillow 13.0.0,
  PyInstaller 6.22.3; `--exclude-module numpy` everywhere.
  - **windows** (`windows-latest`): `pyinstaller --onefile --windowed --name DeskCat`, then the smoke
    test, then `DeskCat-<v>-windows-x64.exe`.
  - **macos** (`macos-latest`, arm64): `.app` bundle → `DeskCat-<v>-macos-arm64.dmg` (`hdiutil`, UDZO,
    with an Applications link).
  - **linux** (`ubuntu-latest`): one-file binary → `desk-cat_<v>_amd64.deb`.
  - **release:** `gh release create v<v>` with the three files, a note and generated notes.
- **macOS and Linux builds are experimental and do not run.** The app calls Windows APIs directly
  (`ctypes.windll` user32/gdi32/kernel32/winmm/shcore, layered windows, `GetAsyncKeyState`), so it
  exits on launch elsewhere. The packages exist to keep the packaging pipeline tested until a port
  (window, input and timer layers) is done. The release notes say so.
- **Exe notes:**
  - Not code-signed: SmartScreen warns on first run.
  - The exe uses the real `%APPDATA%\DeskCat\settings.json` (no Store-Python virtualization), so
    settings from the Store-Python install do not carry over.
  - "Start with Windows" works without code changes: in the frozen build `pythonw.exe` is not next to
    the exe, so the shortcut targets the exe itself. Its argument and "Start in" point into the
    temporary `_MEI…` folder; the app ignores `argv`, and Explorer still launches a shortcut whose
    start folder is missing (tested with a plain shortcut; not yet tested end-to-end with the
    exe's own shortcut). If the exe is moved, re-tick the option.
  - The performance numbers below were measured on the source run under Store Python, not the exe.
- Local build (optional): `pip install pillow==13.0.0 pyinstaller==6.22.3`, then
  `pyinstaller --onefile --windowed --name DeskCat --exclude-module numpy desk_cat.pyw`. Close any
  running Desk Cat first: the single-instance mutex makes a second copy exit at once, which looks
  like a crash.

## Architecture

### Windows (Win32 via ctypes)
- **Cat window:** the Tk root, `overrideredirect(True)`. Its real HWND is
  `GetParent(root.winfo_id())`. The extended style gets
  `WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST` (no taskbar button). It is clickable
  wherever pixels are opaque, for drag and the right-click menu.
- **Mouse (critter) window:** a `tk.Toplevel` with the same treatment plus
  `WS_EX_TRANSPARENT | WS_EX_NOACTIVATE`, so it is fully click-through and never steals focus.
- **Pixels:** `LayeredWindow.show(img, x, y)` converts a PIL RGBA image to premultiplied BGRA
  (`img.convert("RGBa").tobytes("raw", "BGRa")`), memmoves it into a top-down 32-bit DIB section
  and calls `UpdateLayeredWindow(..., ULW_ALPHA)`. Tk never paints these windows. Position is
  passed in each `show` call, and while dragging `SetWindowPos` moves the window instantly.
- Both windows are re-asserted `HWND_TOPMOST` every 2 s, and right after a click on the cat
  (clicking raises the cat's window over the mouse's).
- `SetProcessDpiAwareness(2)` (per-monitor) so cursor and window coordinates are physical pixels.
- `timeBeginPeriod(1)` is held only while the renderer is awake (`DeskCat.set_active`). Calls are
  always balanced, including on quit and in `main()`'s `finally`.
- Single instance via the named mutex `DeskCat.SingleInstance`.

### Coordinate systems
- **Reel space:** all cat and keyboard geometry is authored in the reel's 1080×1920 frame
  coordinates (cat head about (570, 880), keyboard x 276–934, y 1308–1458). The window shows the
  crop `X0, Y0, RW, RH = 150, 640, 810, 840` scaled by `k` (a size preset):
  `SIZES = {"Big": 0.35, "Normal": 0.24, "Small": 0.18, "Mini": 0.13}`.
  `WinCtx.T(x, y) = ((x - X0)·k·SS, (y - Y0)·k·SS)`. `to_reel()` maps screen to reel space (used
  for eye tracking and head hit-testing; `HEAD = (570, 870)`, radius 175).
- **Critter space:** a 180×180 canvas with the feet at y = 172, scaled by `k·CRIT_SCALE`
  (`CRIT_SCALE = 1.25`). `CritCtx.T` has no offset. The critter's screen position `(px, py)` is
  its feet point.
- **Supersampling:** everything is drawn at `SS = 3`, then `img.reduce(SS)` gives the
  anti-aliasing.

### Main loop (`DeskCat.tick`, scheduled with `root.after`)
The cursor is read once per tick (`self.cursor`). Then:
1. `poll(now)`:
   - **Keys:** reads `GetLastInputInfo` (one call). Only if that timestamp changed, or keys are
     still held, does it scan all virtual keys with `GetAsyncKeyState` and diff against
     `keys_down`. A newly pressed key becomes a tap `(time, paw, label)`.
   - **Quick taps:** if input happened, no key is down, nothing was released, the cursor did not
     move and no mouse button is down, it counts as a press+release that fell between polls and
     becomes an unlabeled tap.
   - **Mouse:** cursor movement sets `last_move`; movement over the head starts petting. Button
     down-edges set `click_t`. The password check runs every 0.3 s.
2. `critter.update(now)`: chase physics (below).
3. `animating(now)` decides whether anything on screen can change. That covers: drag, taps,
   hearts, the mouse moving or chasing, a hop, petting, napping, tail sway (always for 6 s
   after input, then a 2.2 s burst every 7 s), a cat blink, or the sitting mouse's
   blink/sniff/ear-twitch windows. Shared timing windows are constants (`CAT_BLINK`,
   `TAIL_BURST`, `MOUSE_*`) used by both the animation code and the scheduler.
4. **Renderer awake** (`set_active(True)`): fixed 60 fps deadlines (`FRAME = 1/60`,
   `next_frame += FRAME`, no drift; after a stall it resyncs instead of bursting). The loop
   wakes at each deadline plus once midway for input, so input is polled at about 120 Hz with
   no 4 ms wake-ups. `draw_frame` builds `state(now)` only on deadlines.
5. **Frame skipping:** `signature(S)` is a tuple of quantized state. The cat is re-rendered and
   pushed only when it changes, and `critter.draw` redraws and pushes only when its image or
   position changed. After two unchanged frames with nothing animating, the renderer sleeps
   (`set_active(False)`), and input is then polled every 16 ms (`IDLE_POLL_MS`).
6. `state(now)` builds a dict `S`: coat, desk, head offset, eye mode (open / blink / slit /
   happy / closed), look target, paw lifts `lp`/`rp`, keycap pops, z's, hearts, click, tail
   `wag`.

### Rendering the cat (`DeskCat.render`), about 1.4 ms per frame
Draw order: optional green-screen fill → tail (per frame) → body layer (cached) → face (eyes,
nose, whiskers; per frame) → keyboard (cached) → paws → effects layer (keycap pops, z's, hearts).
- **Caches:** `self.cached(key, build)` is an LRU (`OrderedDict`, 96 entries) holding cropped
  RGBA layers plus offsets, composited with `alpha_composite`.
  - Body key: `("body", coat, k, hx, hy)`, where `hx, hy` is the rounded head offset. This layer holds the
    silhouette, an outline pass, coat patches clipped through an "L" mask, inner ears and arm
    lines.
  - Keyboard key: `(desk, k)`. The keyboard has 62 rounded keycaps and was the biggest cost
    before caching. The keyboard faces the cat, so its key layout is drawn rotated 180° from the
    viewer's side: space bar at the top edge under the paws, as in the promo reel (v1.0.2;
    earlier versions had it at the bottom).
- **Effects layer:** fading items go on a separate transparent layer and are alpha-composited.
  `ImageDraw` on RGBA overwrites alpha instead of blending, so drawing them directly punched
  holes in the cat.
- **Lines:** `WinCtx.line` overrides PIL's `joint="curve"` (one pie-slice per vertex, slow) with
  a plain polyline plus dot joints.
- **Dark coats:** they get a grey rim (`outline = (78, 78, 78)`) so they stay visible on dark
  desktops.

### The animal mouse (`Critter`)
- **Poses:** `draw_mouse_sitting` (front-facing: big round pink-lined ears, bead eyes, muzzle,
  little hands, tail curl) and `draw_mouse_running` (side view facing right; legs cycle on phase
  `ph`, tail wave, body bob). For leftward motion the image is mirrored with `FLIP_LEFT_RIGHT`.
- **Physics:**
  - **Target:** while chasing (moved within 1.4 s and not dragging the cat), the target is the
    cursor plus `(0.45·side, 1.05·side)`. Otherwise it is `home()`, the left of the keyboard in
    the cat window.
  - **Velocity:** it eases toward `dir · min(1700, dist·7)` px/s with factor
    `1 - exp(-dt·10)`, which is frame-rate independent.
  - **Pose switching:** hysteresis, running above 60 px/s and sitting below 25 px/s. It faces
    the sign of `vx` when `|vx| > 30`.
  - **Leg phase:** advances with distance covered (`speed·dt / (side·0.11)`).
  - **Home:** when not chasing and within 3 px, it snaps to home, so it follows the cat when the
    cat is dragged.
- **Hop on click:** a `sin` arc over 0.35 s, `0.2·side` high.

### UI and settings
- **Drag:** left-drag moves the cat (4 px threshold). A plain left click counts as a pet.
- **Right-click menu:**
  - Coat (pepper, gold, calico, greywhite, silver, mochi, luna, tortie)
  - Size
  - Desk colours (classic, mint, navy, pink)
  - Show key letters
  - Green screen
  - Start with Windows (creates or removes `Desk Cat.lnk` in the user's Startup folder via a
    PowerShell `WScript.Shell` call)
  - Move to bottom-right
  - Quit
- **Settings:** JSON with `coat, size, desk, letters, green, x, y, nap_after`. The code writes to
  `%APPDATA%\DeskCat\settings.json`, **but** Microsoft Store Python virtualizes AppData writes,
  so the real file is at
  `%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.3.13_qbz5n2kfra8p0\LocalCache\Roaming\DeskCat\settings.json`.
  The Startup shortcut, written by a child PowerShell, does land in the real Startup folder
  (verified).

## Performance (measured on the user's machine, 2026-12-03 optimisation pass)
Medians of 3 interleaved 6 s runs after a 1.5 s warm-up, with synthetic input (F24 key at 8/s,
injected mouse moves at about 125 Hz).
| Situation | CPU (one core) | Render loop |
|---|---|---|
| Idle (animations at 60 fps, renderer sleeps between them) | ~7 % | 60.0 fps on deadlines, sd 0.55 ms |
| Typing / mouse chasing / both | ~21–22 % | 60 fps, 1 % low ~54 fps, frame-time sd ~0.75 ms |
| Cat render | ~1.4–2.0 ms per frame (median) | |

Memory (median of 3 fresh launches): about 20 MB private bytes, 38 MB working set, 20 MB
private working set, 5 threads. Before the numpy removal it was 767 MB private (mostly
reserved commit), 49 MB working set, 27 MB private working set and 28 threads.

Tried and rejected, both measured: caching the running-mouse sprites (saves at most about 0.65 %
CPU for +4–12 MB) and merging the body and keyboard into one cached layer (slower: the merged
bounding box blends about 59 % more pixels).

History: the first version used ~27 % idle and ~48 % active at 30 fps. The fixes were the cached
keyboard and body layers, the cheap line joints, `RGBa` premultiply, frame skipping by
signature, `GetLastInputInfo` gating of the 248-key scan, and burst tail sway.

## Known limitations
- Password detection only sees native Win32 `Edit` controls. Browsers, Electron and UWP apps are
  not detected, so the user can turn off "Show key letters" when screen sharing.
- Mouse wheel scrolling changes `GetLastInputInfo`. With no key down and no cursor move, it is
  counted as an unlabeled paw tap.
- Key polling, not a hook. A key pressed and released between two polls becomes an unlabeled
  tap. Keys pressed while an elevated (admin) window has focus may not be seen.
- Windows only. Multi-monitor works through virtual-screen metrics, but mixed-DPI setups have
  not been tested.
- Tk handles the event loop. Rendering runs on the UI thread, so a slow frame delays input
  polling.
- `catart.py` is a trimmed copy of part of `cat_reel.py`. A change to one is not reflected in
  the other.
- While the renderer sleeps, input is polled with `after(16)` without the 1 ms timer. If no
  other program on the PC raises the timer resolution, idle polling can stretch to about 31 ms.
  On the test machine, the first key after sleep measured 4 ms median and 14 ms max.
- An intermittent "missed press, then extra tap" pattern is pre-existing and comes from the
  polling heuristics: about 1 run in 3 of typing while moving the mouse, with one key matched
  about 130 ms late. Left alone on purpose; Raw Input would fix it.

## Privacy stance
Keys are read only to animate the paws and show the pressed letter for under a second. Nothing
is logged, stored or sent anywhere. No network code.

## Ideas discussed / possible next steps
- System-tray icon (pystray) for the menu.
- Exact key events: the next-phase proposal (`C:\PC\desk_cat_dev\PROPOSAL_next_phase.md`)
  recommends Raw Input (`RegisterRawInputDevices` + `RIDEV_INPUTSINK`, event-driven) with the
  current polling as fallback, plus frame-pacing work (GC check, high-resolution waitable timer,
  optional vblank alignment). Low-level hooks (`WH_KEYBOARD_LL`) were rejected: a stalled Python
  delays everyone's typing, and antivirus flags them. Not implemented yet; awaiting approval.
- More cat reactions: following the mouse around the screen, catching it, reacting to
  Backspace/Enter, typing-speed moods.
- ~~Package as a single `.exe` (PyInstaller)~~: done, see "Build and release".
- Port to macOS and Linux so the `.dmg` and `.deb` actually run.
- Move rendering to a GPU or vector backend (e.g. Skia, or a WebView with SVG) for even lower
  CPU.
