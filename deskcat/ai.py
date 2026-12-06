"""AI chat: find the AI apps already installed on this PC and talk to the one the user connects.

Providers (PROVIDERS):
- Command-line AIs that use the user's own sign-in: Claude Code (`claude`), Gemini CLI (`gemini`), Codex CLI
  (`codex`). Each is run once per message, with the user's text on stdin only (never on a command line, never
  through a shell), in an empty temporary folder, with every tool, MCP server and settings file switched off
  where the CLI allows it. A CLI whose tool-free mode could not be confirmed is shown but not connectable.
- Local model servers with the OpenAI-compatible API: Ollama (11434), LM Studio (1234), Jan (1337). Only
  http://127.0.0.1 is ever contacted; the chat stays on this PC.

Nothing is stored: the conversation lives in memory until "New chat" or quit. What the user types in the
chat goes only to the provider they connected.

Threads: detection and replies run on worker threads; results reach the Tk thread only through the
`on_change` callback the app passes (it uses call_soon). Public methods are called on the Tk thread.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x00000010
REPLY_TIMEOUT_S = 180
DETECT_TIMEOUT_S = 15
PROBE_TIMEOUT_S = 1.5
MAX_INPUT_CHARS = 4000           # one message
MAX_HISTORY_CHARS = 12000        # what is sent: the newest messages that fit
MAX_REPLY_CHARS = 20000
MAX_MESSAGES = 200               # kept in memory for the window

SYSTEM_CAT = ("You are Desk Cat, a small friendly cartoon cat who lives on the user's computer desktop and sits on "
              "a tiny keyboard. Answer the user's question helpfully and correctly. Write plain text (no Markdown "
              "headings, tables or code fences unless the user asks for code) and keep replies short unless the "
              "user asks for more. A light, playful cat touch now and then is welcome, but never at the cost of a "
              "clear answer. Don't use emoji (the chat can't show them). You cannot use tools, files or the "
              "internet here.")
SYSTEM_PLAIN = ("You are a helpful assistant inside Desk Cat, a desktop pet app. Write plain text (no Markdown "
                "headings, tables or code fences unless the user asks for code) and keep replies short unless the "
                "user asks for more. Don't use emoji (the chat can't show them). You cannot use tools, files or the "
                "internet here.")

LOCAL_HOST = "127.0.0.1"


# ------------------------------------------------------------------ provider table
def _localappdata(*parts):
    return os.path.join(os.environ.get("LOCALAPPDATA", ""), *parts)


PROVIDERS = [
    dict(id="claude", name="Claude Code", kind="cli", command="claude", icon="terminal",
         blurb="Uses your Claude sign-in", url="https://claude.com/product/claude-code"),
    dict(id="gemini", name="Gemini CLI", kind="cli", command="gemini", icon="terminal",
         blurb="Uses your Google sign-in", url="https://github.com/google-gemini/gemini-cli"),
    dict(id="codex", name="Codex CLI", kind="cli", command="codex", icon="terminal",
         blurb="Uses your OpenAI sign-in", url="https://developers.openai.com/codex/cli"),
    dict(id="ollama", name="Ollama", kind="http", port=11434, icon="chip",
         blurb="Runs models on this PC", url="https://ollama.com/download",
         apps=[("Programs", "Ollama", "ollama app.exe")], command="ollama",
         start_hint="Open Ollama, then click Rescan.",
         model_hint="No model yet. In a terminal run: ollama pull llama3.2"),
    dict(id="lmstudio", name="LM Studio", kind="http", port=1234, icon="chip",
         blurb="Runs models on this PC", url="https://lmstudio.ai",
         apps=[("Programs", "LM Studio", "LM Studio.exe"), ("Programs", "lm-studio", "LM Studio.exe")],
         command="lms", start_hint="In LM Studio, start the local server (Developer tab), then click Rescan.",
         model_hint="No model yet. Download one in LM Studio."),
    dict(id="jan", name="Jan", kind="http", port=1337, icon="chip",
         blurb="Runs models on this PC", url="https://jan.ai",
         apps=[("Programs", "Jan", "Jan.exe"), ("Programs", "jan", "Jan.exe")], command=None,
         start_hint="In Jan, turn on the Local API Server (Settings), then click Rescan.",
         model_hint="No model yet. Download one in Jan."),
]
PROVIDER_IDS = tuple(p["id"] for p in PROVIDERS)
BY_ID = {p["id"]: p for p in PROVIDERS}

# Status of one provider after detection:
#   ready        can chat now                          -> Connect / Connected
#   signin       installed, not signed in (CLI)        -> Sign in
#   not_running  installed, its local server is off    -> Open it
#   no_model     server runs but has no model          -> (hint)
#   unsupported  installed, but Desk Cat can't make it tool-free -> (hint)
#   missing      not found                             -> Get it
READY, SIGNIN, NOT_RUNNING, NO_MODEL, UNSUPPORTED, MISSING = (
    "ready", "signin", "not_running", "no_model", "unsupported", "missing")


# ------------------------------------------------------------------ process helpers
def _subprocess_env():
    env = dict(os.environ)
    for k in list(env):
        if k == "CLAUDECODE" or k.startswith("CLAUDE_CODE_"):   # we are not a nested Claude Code session
            env.pop(k, None)
        elif k.startswith("_PYI_") or k == "_MEIPASS2":           # PyInstaller's own: a frozen child (the
            env.pop(k, None)                                      # restarted cat) would look for our temp dir
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


class _DllDirReset:
    """PyInstaller onefile sets SetDllDirectory(_MEIPASS); a child process would inherit that search path.
    Clear it while a child starts (frozen builds only), then put it back."""

    def __enter__(self):
        self.prev = None
        if getattr(sys, "frozen", False) and sys.platform == "win32":
            try:
                import ctypes
                k32 = ctypes.windll.kernel32
                buf = ctypes.create_unicode_buffer(1024)
                if k32.GetDllDirectoryW(1024, buf):
                    self.prev = buf.value
                k32.SetDllDirectoryW(None)
            except Exception:
                self.prev = None
        return self

    def __exit__(self, *exc):
        if self.prev:
            try:
                import ctypes
                ctypes.windll.kernel32.SetDllDirectoryW(self.prev)
            except Exception:
                pass
        return False


_POPEN_LOCK = threading.Lock()


def popen(argv, **kw):
    """subprocess.Popen without a console window and without inheriting the frozen app's DLL directory."""
    kw.setdefault("creationflags", CREATE_NO_WINDOW)
    kw.setdefault("env", _subprocess_env())
    with _POPEN_LOCK, _DllDirReset():
        return subprocess.Popen(argv, **kw)


class Runner:
    """Runs one CLI call; `kill()` (any thread) stops it. Text goes in on stdin, comes out of stdout."""

    def __init__(self):
        self._proc = None
        self._lock = threading.Lock()
        self.killed = False

    def run(self, argv, stdin_text, *, timeout=REPLY_TIMEOUT_S, cwd=None):
        """-> (exit code, stdout text, stderr text). Raises TimeoutError, OSError."""
        with self._lock:
            if self.killed:
                raise InterruptedError("cancelled")
            self._proc = popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               cwd=cwd)
        p = self._proc
        try:
            out, err = p.communicate((stdin_text or "").encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            self.kill()
            p.communicate()
            raise TimeoutError("no answer in time")
        if self.killed:
            raise InterruptedError("cancelled")
        return p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    def kill(self):
        with self._lock:
            self.killed = True
            p = self._proc
        if p is not None and p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass


def _empty_dir():
    d = os.path.join(tempfile.gettempdir(), "DeskCat-chat")
    os.makedirs(d, exist_ok=True)
    return d


# ------------------------------------------------------------------ finding the CLIs
def find_claude(which=shutil.which, exists=os.path.isfile):
    """claude.exe if it can be found (called directly: no .cmd shim, no shell), else the shim, else None."""
    hit = which("claude")
    cands = []
    if hit and hit.lower().endswith(".exe"):
        cands.append(hit)
    if hit:                                                    # npm shim: <prefix>\claude(.cmd)
        cands.append(os.path.join(os.path.dirname(hit), "node_modules", "@anthropic-ai", "claude-code", "bin",
                                  "claude.exe"))
    cands.append(os.path.join(os.path.expanduser("~"), ".local", "bin", "claude.exe"))   # native installer
    cands.append(os.path.join(os.environ.get("APPDATA", ""), "npm", "node_modules", *CLAUDE_NPM_EXE))
    cands += packaged_npm_claude()
    for c in cands:
        if c and exists(c):
            return c
    return hit


CLAUDE_NPM_EXE = ("@anthropic-ai", "claude-code", "bin", "claude.exe")


def packaged_npm_claude(glob=None):
    """claude.exe installed with `npm i -g` from inside a packaged (MSIX) app's terminal, e.g. the Claude
    desktop app or Microsoft Store Python: Windows keeps that npm folder in the app's private
    %LOCALAPPDATA%\\Packages\\<app>\\LocalCache\\Roaming\\npm, so it is invisible at %APPDATA%\\npm."""
    import glob as _glob
    base = os.environ.get("LOCALAPPDATA", "")
    if not base:
        return []
    pattern = os.path.join(base, "Packages", "*", "LocalCache", "Roaming", "npm", "node_modules", *CLAUDE_NPM_EXE)
    return sorted((glob or _glob.glob)(pattern))


def claude_chat_argv(exe, system):
    """A one-shot, tool-free Claude Code call: no tools, no MCP servers, no settings files (so no hooks or
    plugins of the user's), no saved session. The prompt comes on stdin."""
    return [exe, "-p", "--restricted", "--tools", "", "--strict-mcp-config", "--setting-sources", "",
            "--no-session-persistence", "--system-prompt", system, "--output-format", "text"]


def parse_claude_status(text):
    """`claude auth status` JSON -> True (signed in) / False (signed out) / None (unknown output)."""
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return None
    v = data.get("loggedIn") if isinstance(data, dict) else None
    return v if isinstance(v, bool) else None


def claude_error(code, out, err):
    """Plain words for a failed Claude Code call."""
    text = (err or "") + "\n" + (out or "")
    low = text.lower()
    if "not logged in" in low or "/login" in low or "please run" in low and "login" in low:
        return "Claude Code isn't signed in. Open Settings, then AI, and click Sign in.", SIGNIN
    if "unknown option" in low or "unknown argument" in low:
        return "This Claude Code is too old for Desk Cat. Update it, then try again.", None
    if "credit" in low or "usage limit" in low or "rate limit" in low or "quota" in low:
        return first_line(text, "Claude Code hit a usage limit. Try again later."), None
    return first_line(text, "Claude Code couldn't answer (exit code %s)." % code), None


def first_line(text, fallback):
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line[:200]
    return fallback


# ------------------------------------------------------------------ local servers (OpenAI-compatible)
def _local_url(port, path):
    return "http://%s:%d%s" % (LOCAL_HOST, int(port), path)


def _http_json(url, payload=None, timeout=PROBE_TIMEOUT_S):
    if not url.startswith("http://%s:" % LOCAL_HOST):
        raise ValueError("refusing a non-local address")
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never through a proxy
    with opener.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def list_models(port, timeout=PROBE_TIMEOUT_S, http=_http_json):
    """Model ids the local server offers, or None if nothing answers on the port."""
    try:
        data = http(_local_url(port, "/v1/models"), timeout=timeout)
    except (OSError, ValueError):
        return None
    items = data.get("data") if isinstance(data, dict) else None
    out = []
    for m in items or []:
        mid = m.get("id") if isinstance(m, dict) else None
        if isinstance(mid, str) and mid and "embed" not in mid.lower():
            out.append(mid)
    return out


def local_chat(port, model, messages, timeout=REPLY_TIMEOUT_S, http=_http_json):
    data = http(_local_url(port, "/v1/chat/completions"),
                {"model": model, "messages": messages, "stream": False}, timeout=timeout)
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise ValueError("the local AI sent an answer Desk Cat couldn't read")


def local_error(ex, name):
    if isinstance(ex, urllib.error.HTTPError):
        try:
            body = json.loads(ex.read().decode("utf-8", "replace"))
            msg = body.get("error")
            msg = msg.get("message") if isinstance(msg, dict) else msg
        except Exception:
            msg = None
        return first_line(str(msg or ""), "%s returned an error (HTTP %s)." % (name, ex.code))
    if isinstance(ex, (TimeoutError,)) or "timed out" in str(ex).lower():
        return "%s took too long to answer." % name
    if isinstance(ex, OSError):
        return "%s isn't running. Open it and try again." % name
    return first_line(str(ex), "%s couldn't answer." % name)


# ------------------------------------------------------------------ conversation -> request
def trim_history(messages, limit=MAX_HISTORY_CHARS):
    """The newest messages (role/text dicts, errors skipped) whose text fits in `limit` characters; always at
    least the last one."""
    out, total = [], 0
    for m in reversed([m for m in messages if not m.get("error")]):
        n = len(m["text"])
        if out and total + n > limit:
            break
        out.append(m)
        total += n
    out.reverse()
    while out and out[0]["role"] != "user":                     # start on a user turn
        out.pop(0)
    return out


def transcript(messages):
    """Conversation for a one-shot CLI call (stdin). A single message is sent as it is."""
    if len(messages) == 1:
        return messages[0]["text"]
    lines = ["Here is our conversation so far. Reply to my last message only.", ""]
    for m in messages:
        lines.append(("Me: " if m["role"] == "user" else "You: ") + m["text"])
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def clean_reply(text):
    text = (text or "").replace("\r\n", "\n").strip()
    return text[:MAX_REPLY_CHARS]


# ------------------------------------------------------------------ detection
def _app_installed(p, exists=os.path.isfile, which=shutil.which):
    for parts in p.get("apps", ()):
        path = _localappdata(*parts)
        if exists(path):
            return path
    cmd = p.get("command")
    return which(cmd) if cmd else None


def detect_one(p, *, which=shutil.which, run=None, models=list_models, exists=os.path.isfile):
    """-> dict(id, name, status, detail, model, path). Never raises."""
    info = dict(id=p["id"], name=p["name"], status=MISSING, detail="Not found on this PC", model=None, path=None)
    try:
        if p["id"] == "claude":
            exe = find_claude(which, exists)
            if not exe:
                return info
            info["path"] = exe
            code, out, err = (run or _run_quick)([exe, "auth", "status"])
            signed = parse_claude_status(out)
            if signed is False:
                info.update(status=SIGNIN, detail="Installed · not signed in")
            else:
                info.update(status=READY, detail=p["blurb"])
            return info
        if p["kind"] == "cli":                                   # gemini, codex: no documented tool-free mode
            exe = which(p["command"])
            info.update(path=exe, status=UNSUPPORTED,
                        detail=("Installed · not" if exe else "Not") + " supported yet (its tools can't be switched off)")
            return info
        found = models(p["port"])
        if found is None:
            path = _app_installed(p, exists, which)
            if path:
                info.update(status=NOT_RUNNING, detail="Installed · not running", path=path)
            return info
        if not found:
            info.update(status=NO_MODEL, detail=p["model_hint"])
            return info
        info.update(status=READY, detail="%s · on this PC" % found[0], model=found[0])
        return info
    except Exception as ex:                                     # a broken install never breaks the page
        info.update(status=MISSING, detail="Couldn't check (%s)" % type(ex).__name__)
        return info


def _run_quick(argv):
    r = Runner()
    return r.run(argv, "", timeout=DETECT_TIMEOUT_S, cwd=_empty_dir())


# ------------------------------------------------------------------ the assistant (Tk-thread facade)
class Assistant:
    """Detection results + the connected provider + one in-memory chat.

    snapshot() -> dict(scan, providers, connected, connected_name, state, messages, error)
      scan: "idle" | "scanning"; state: "idle" | "thinking"
      messages: [dict(role "user"|"assistant", text, error bool)]
    """

    def __init__(self, on_change, *, provider=None, cat_voice=True, thread=True, detect=detect_one,
                 runner_factory=Runner, http=_http_json, clock=time.time):
        self.on_change = on_change
        self._thread, self._detect, self._runner_factory, self._http, self._clock = (
            thread, detect, runner_factory, http, clock)
        self._lock = threading.Lock()
        self.results = {p["id"]: dict(id=p["id"], name=p["name"], status=MISSING, detail="", model=None, path=None)
                        for p in PROVIDERS}
        self.scanned = False
        self.scan_state = "idle"
        self.connected = provider if provider in BY_ID else None
        self.cat_voice = bool(cat_voice)
        self.messages = []
        self.state = "idle"
        self._gen = 0
        self._runner = None

    # ---------------------------------------------------------------- state
    def snapshot(self):
        with self._lock:
            prov = [dict(self.results[p["id"]], blurb=p["blurb"], url=p["url"], kind=p["kind"], icon=p["icon"])
                    for p in PROVIDERS]
            return dict(scan=self.scan_state, scanned=self.scanned, providers=prov, connected=self.connected,
                        connected_name=BY_ID[self.connected]["name"] if self.connected else None,
                        state=self.state, messages=[dict(m) for m in self.messages], cat_voice=self.cat_voice)

    def _changed(self):
        try:
            self.on_change()
        except Exception:
            pass

    def _spawn(self, fn, *args):
        if self._thread:
            threading.Thread(target=fn, args=args, name="deskcat-ai", daemon=True).start()
        else:
            fn(*args)

    # ---------------------------------------------------------------- detection
    def scan(self):
        with self._lock:
            if self.scan_state == "scanning":
                return False
            self.scan_state = "scanning"
        self._changed()
        self._spawn(self._scan_worker)
        return True

    def _scan_worker(self):
        found = {}
        threads = []

        def one(p):
            found[p["id"]] = self._detect(p)
        for p in PROVIDERS:                                     # probes run side by side (each <= ~1.5 s)
            if self._thread:
                t = threading.Thread(target=one, args=(p,), daemon=True)
                t.start()
                threads.append(t)
            else:
                one(p)
        for t in threads:
            t.join(DETECT_TIMEOUT_S + 5)
        with self._lock:
            for pid, info in found.items():
                self.results[pid] = info
            self.scanned = True
            self.scan_state = "idle"
        self._changed()

    def status(self, pid):
        with self._lock:
            return self.results.get(pid, {}).get("status")

    def connect(self, pid):
        """Connect a provider that is ready (the app saves the choice). Starts a fresh chat."""
        if pid is not None and self.status(pid) != READY:
            return False
        self.new_chat(notify=False)
        with self._lock:
            self.connected = pid
        self._changed()
        return True

    def set_cat_voice(self, on):
        self.cat_voice = bool(on)

    # ---------------------------------------------------------------- actions for a provider row
    def sign_in(self, pid):
        """Claude Code: open a console window running `claude auth login`; rescan when it closes."""
        info = self.results.get(pid) or {}
        if pid != "claude" or not info.get("path"):
            return False
        try:
            proc = popen([info["path"], "auth", "login"], creationflags=CREATE_NEW_CONSOLE, cwd=_empty_dir())
        except OSError:
            return False

        def wait():
            try:
                proc.wait()
            finally:
                self.scan()
        self._spawn(wait)
        return True

    def open_app(self, pid):
        info = self.results.get(pid) or {}
        path = info.get("path")
        if not path or not path.lower().endswith(".exe"):
            return False
        try:
            os.startfile(path)
        except OSError:
            return False
        return True

    # ---------------------------------------------------------------- chat
    def new_chat(self, notify=True):
        with self._lock:
            self._gen += 1
            runner, self._runner = self._runner, None
            self.messages = []
            self.state = "idle"
        if runner is not None:
            runner.kill()
        if notify:
            self._changed()

    def cancel(self):
        """Stop a reply in progress (quit / app stop). The question stays in the chat."""
        with self._lock:
            self._gen += 1
            runner, self._runner = self._runner, None
            self.state = "idle"
        if runner is not None:
            runner.kill()

    def send(self, text):
        text = (text or "").strip()
        if not text:
            return False
        with self._lock:
            if self.state == "thinking":
                return False
            if not self.connected:
                return False
            self.messages.append(dict(role="user", text=text[:MAX_INPUT_CHARS], error=False))
            del self.messages[:-MAX_MESSAGES]
            self.state = "thinking"
            self._gen += 1
            gen = self._gen
            pid = self.connected
            history = trim_history(self.messages)
            info = dict(self.results.get(pid) or {})
            system = SYSTEM_CAT if self.cat_voice else SYSTEM_PLAIN
            runner = self._runner = self._runner_factory() if BY_ID[pid]["kind"] == "cli" else None
        self._changed()
        self._spawn(self._reply_worker, gen, pid, info, history, system, runner)
        return True

    def _reply_worker(self, gen, pid, info, history, system, runner):
        name = BY_ID[pid]["name"]
        status = None
        try:
            if pid == "claude":
                exe = info.get("path") or find_claude()
                if not exe:
                    raise OSError("Claude Code isn't installed any more.")
                code, out, err = runner.run(claude_chat_argv(exe, system), transcript(history), cwd=_empty_dir())
                if code != 0 or not out.strip():
                    msg, status = claude_error(code, out, err)
                    raise _Friendly(msg)
                reply = clean_reply(out)
            elif BY_ID[pid]["kind"] == "http":
                p = BY_ID[pid]
                model = info.get("model")
                if not model:
                    models = list_models(p["port"], http=self._http)
                    if not models:
                        raise _Friendly(p["model_hint"] if models == [] else "%s isn't running. Open it and try again."
                                        % name)
                    model = models[0]
                msgs = [dict(role="system", content=system)] + [
                    dict(role=m["role"], content=m["text"]) for m in history]
                reply = clean_reply(local_chat(p["port"], model, msgs, http=self._http))
                if not reply:
                    raise _Friendly("%s sent an empty answer." % name)
            else:
                raise _Friendly("%s isn't supported yet." % name)
            ok = True
        except InterruptedError:
            return
        except _Friendly as ex:
            reply, ok = str(ex), False
        except TimeoutError:
            reply, ok = "%s took too long to answer." % name, False
        except Exception as ex:
            reply = local_error(ex, name) if BY_ID[pid]["kind"] == "http" else first_line(
                str(ex), "%s couldn't answer." % name)
            ok = False
        with self._lock:
            if gen != self._gen:                                 # New chat / cancel happened meanwhile
                return
            self.messages.append(dict(role="assistant", text=reply, error=not ok))
            del self.messages[:-MAX_MESSAGES]
            self.state = "idle"
            self._runner = None
            if status and pid in self.results:
                self.results[pid] = dict(self.results[pid], status=status, detail="Installed · not signed in")
        self._changed()


class _Friendly(Exception):
    """An error message already written for the user."""
