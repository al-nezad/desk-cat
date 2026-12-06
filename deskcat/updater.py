"""In-app updates: ask GitHub for the latest release, download DeskCat-Setup.exe, verify it, install it.

Network use (the only network code in Desk Cat): one HTTPS GET to the GitHub releases API per check
(automatic at most once a day when "Check for updates automatically" is on, or when the user clicks), and
the installer download when the user clicks "Update now". Nothing about the user or what they type is sent.

Threads: checks and downloads run on a worker thread; results reach the Tk thread only through
`on_change` (the app passes a function that uses call_soon). `launch()` runs on the Tk thread.
Updating is supported only for the frozen (installed/portable) exe; a source checkout shows the news but
updates with git.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

REPO = "al-nezad/desk-cat"
API_LATEST = "https://api.github.com/repos/%s/releases/latest" % REPO
ASSET_NAME = "DeskCat-Setup.exe"
CHECK_EVERY_S = 24 * 3600
TIMEOUT_S = 20
MAX_NOTES = 4000
ALLOWED_HOSTS = ("github.com", "api.github.com", "objects.githubusercontent.com",
                 "release-assets.githubusercontent.com")
INSTALL_ARGS = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER"]
WAIT_ARG = "/DESKCATWAIT"
LOG_NAME = "DeskCat-update.log"
SETUP_GLOB_PREFIX, SETUP_GLOB_SUFFIX = "DeskCat-Setup-", ".exe"


def cache_dir():
    """Where "Update now" downloads the installer: %LOCALAPPDATA%/DeskCat/cache (created on demand)."""
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return os.path.join(base, "DeskCat", "cache")


def clean_cache(dirs=None):
    """Delete downloaded installers left from earlier updates (run at start, after the update is done).
    Also clears the %TEMP% leftovers of v1.1.2 / v1.1.3. Files still in use are skipped. Returns the count."""
    n = 0
    for d in dirs if dirs is not None else (cache_dir(), tempfile.gettempdir()):
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in names:
            if name.startswith(SETUP_GLOB_PREFIX) and name.endswith(SETUP_GLOB_SUFFIX):
                try:
                    os.remove(os.path.join(d, name))
                    n += 1
                except OSError:
                    pass                                  # still running / locked: next start
    return n
CREATE_NO_WINDOW = 0x08000000


def parse_version(text):
    """'v1.2.3' / '1.2.3' / '1.1-dev' -> (1, 2, 3) / (1, 1). Non-numeric tails are ignored."""
    m = re.match(r"\s*v?(\d+(?:\.\d+)*)", str(text or ""))
    return tuple(int(p) for p in m.group(1).split(".")) if m else ()


def is_newer(latest, current):
    a, b = parse_version(latest), parse_version(current)
    n = max(len(a), len(b))
    return bool(a) and a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def _host_ok(url):
    m = re.match(r"https://([^/:]+)", url or "")
    return bool(m) and any(m.group(1) == h or m.group(1).endswith("." + h) for h in ALLOWED_HOSTS)


def _request(url):
    if not _host_ok(url):
        raise ValueError("refusing non-GitHub URL")
    return urllib.request.Request(url, headers={"User-Agent": "DeskCat-updater",
                                                "Accept": "application/vnd.github+json"})


def fetch_latest(timeout=TIMEOUT_S):
    with urllib.request.urlopen(_request(API_LATEST), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def download(url, dest, expected_size=0, progress=None, timeout=TIMEOUT_S):
    """Stream url to dest; progress(fraction). Returns the sha256 hex digest of what was written."""
    h = hashlib.sha256()
    with urllib.request.urlopen(_request(url), timeout=timeout) as r, open(dest, "wb") as f:
        if not _host_ok(r.geturl()):
            raise ValueError("download redirected outside GitHub")
        total = int(r.headers.get("Content-Length") or expected_size or 0)
        done = 0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if progress and total:
                progress(min(1.0, done / total))
    return h.hexdigest()


def release_info(data, current):
    """GitHub 'latest release' JSON -> dict(latest, notes, url, size, sha256, newer) or raise ValueError."""
    tag = data.get("tag_name") or ""
    asset = next((a for a in data.get("assets") or [] if a.get("name") == ASSET_NAME), None)
    if asset is None:
        raise ValueError("the latest release has no installer")
    digest = asset.get("digest") or ""
    if not digest.startswith("sha256:"):
        raise ValueError("the installer has no checksum")
    notes = (data.get("body") or "").split("\n---\n", 1)[0].strip()     # what's new, not download help
    return dict(latest=tag.lstrip("v"), notes=notes[:MAX_NOTES], url=asset.get("browser_download_url"),
                size=int(asset.get("size") or 0), sha256=digest.split(":", 1)[1].lower(),
                newer=is_newer(tag, current))


def friendly(ex):
    """An error message a user can act on (never a stack trace)."""
    text = str(ex)
    if isinstance(ex, (OSError, TimeoutError)) and not isinstance(ex, PermissionError):
        return "Couldn't reach GitHub. Check your internet connection and try again."
    if "checksum" in text or "doesn't match" in text:
        return "The download was damaged, so it wasn't installed. Try again."
    return text[:1].upper() + text[1:] if text else "Something went wrong. Try again."


class Updater:
    """State machine for update_info(). All public methods are called on the Tk thread."""

    def __init__(self, current, supported, on_change, *, fetch=fetch_latest, fetch_file=download,
                 launcher=None, clock=time.time, tempdir=None, thread=True):
        self.on_change = on_change
        self._fetch, self._download, self._clock = fetch, fetch_file, clock
        self._launcher = launcher or launch_installer
        self._tempdir = tempdir                       # None: cache_dir(), created when an update downloads
        self._thread = thread
        self._lock = threading.Lock()
        self._busy = False
        self.release = None                       # last release_info()
        self.installer = None                     # verified installer path, ready to run
        self.info = dict(state="idle", current=str(current), latest=None, notes="", size=0, progress=0.0,
                         error=None, checked_at=None, supported=bool(supported), auto=True)

    # ---------------------------------------------------------------- Tk thread
    def snapshot(self):
        with self._lock:
            return dict(self.info)

    def due(self, last_check, auto):
        return bool(auto) and (last_check is None or self._clock() - last_check >= CHECK_EVERY_S)

    def check(self):
        if not self._claim("checking"):
            return False
        self._run(self._check_worker)
        return True

    def install(self):
        if not self.info["supported"] or self.release is None or not self.release["newer"]:
            return False
        if not self._claim("downloading"):
            return False
        self._run(self._install_worker)
        return True

    # ---------------------------------------------------------------- workers
    def _claim(self, state):
        with self._lock:
            if self._busy:
                return False
            self._busy = True
            self.info.update(state=state, error=None, progress=0.0)
        self._changed()
        return True

    def _run(self, fn):
        if self._thread:
            threading.Thread(target=fn, name="deskcat-updater", daemon=True).start()
        else:
            fn()

    def _set(self, **kw):
        with self._lock:
            self.info.update(kw)
        self._changed()

    def _changed(self):
        try:
            self.on_change()
        except Exception:
            pass

    def _done(self, **kw):
        with self._lock:
            self._busy = False
            self.info.update(kw)
        self._changed()

    def _check_worker(self):
        try:
            rel = release_info(self._fetch(), self.info["current"])
        except Exception as ex:
            self._done(state="error", error=friendly(ex), checked_at=self._clock())
            return
        self.release = rel
        self._done(state="available" if rel["newer"] else "none", latest=rel["latest"], notes=rel["notes"],
                   size=rel["size"], checked_at=self._clock())

    def _install_worker(self):
        rel = self.release
        safe = re.sub(r"[^0-9A-Za-z.\-]", "", rel["latest"])[:32] or "new"     # the tag only names a temp file
        folder = self._tempdir or cache_dir()
        dest = os.path.join(folder, SETUP_GLOB_PREFIX + safe + SETUP_GLOB_SUFFIX)
        try:
            os.makedirs(folder, exist_ok=True)
            clean_cache([folder])                         # an older, unfinished download
            got = self._download(rel["url"], dest, rel["size"], lambda f: self._set(progress=f))
            if got.lower() != rel["sha256"]:
                try:
                    os.remove(dest)
                except OSError:
                    pass
                raise ValueError("the installer's checksum doesn't match")
        except Exception as ex:
            self._done(state="error", error=friendly(ex), progress=0.0)
            return
        self.installer = dest
        self._done(state="installing", progress=1.0)

    # ---------------------------------------------------------------- Tk thread, after "installing"
    def launch(self):
        """Start the verified installer (it waits for this app to quit, installs silently, restarts it)."""
        if self.installer and os.path.isfile(self.installer):
            self._launcher(self.installer)
            return True
        return False


def install_argv(path):
    """The installer's command line. /DESKCATWAIT makes the setup wait (up to 30 s, installer.iss) until this
    app has quit and released its single-instance mutex; /LOG leaves %TEMP%\\DeskCat-update.log behind."""
    log = os.path.join(os.path.dirname(path) or tempfile.gettempdir(), LOG_NAME)
    return [path] + INSTALL_ARGS + [WAIT_ARG, "/LOG=" + log]


def launch_installer(path, extra=()):
    """Start the verified installer directly: no shell, so no quoting to get wrong. (v1.1.2 and v1.1.3 went
    through `cmd /c "... \\"path\\" ..."`; cmd.exe doesn't understand \\" and the setup never started.)
    Returns the Popen. The app quits right after; the setup waits for that, installs, and restarts the cat."""
    from .ai import popen                       # no console window, no inherited PyInstaller DLL directory
    return popen(install_argv(path) + list(extra), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                 stderr=subprocess.DEVNULL, close_fds=True, cwd=os.path.dirname(path) or None)


def is_supported():
    """Self-update only makes sense for the built exe (installed or portable), not a source checkout."""
    return bool(getattr(sys, "frozen", False))
