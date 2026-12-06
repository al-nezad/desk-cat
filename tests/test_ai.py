"""AI chat backend (deskcat/ai.py): detection, Claude Code argv, error words, history trimming, the chat
state machine, and the OpenAI-compatible local path against a real stdlib HTTP server on 127.0.0.1.

No real AI is contacted: the CLI is a fake Runner (or a tiny Python script), the local server is a fake."""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from tests import helpers  # noqa: F401  (isolated APPDATA, hidden windows)
from deskcat import ai


class FakeRunner:
    calls = []
    result = (0, "Purr. That's 360.", "")

    def __init__(self):
        self.killed = False

    def run(self, argv, stdin_text, **kw):
        FakeRunner.calls.append((argv, stdin_text, kw))
        if isinstance(FakeRunner.result, Exception):
            raise FakeRunner.result
        return FakeRunner.result

    def kill(self):
        self.killed = True


def ready_detect(p):
    if p["id"] == "claude":
        return dict(id="claude", name="Claude Code", status=ai.READY, detail="ok", model=None, path=r"C:\x\claude.exe")
    return dict(id=p["id"], name=p["name"], status=ai.MISSING, detail="", model=None, path=None)


def make(**kw):
    changes = []
    a = ai.Assistant(lambda: changes.append(1), thread=False, detect=ready_detect, runner_factory=FakeRunner, **kw)
    return a, changes


class ClaudeArgv(unittest.TestCase):
    def test_tool_free_flags(self):
        argv = ai.claude_chat_argv(r"C:\c\claude.exe", "SYS")
        self.assertEqual(argv[0], r"C:\c\claude.exe")
        self.assertIn("-p", argv)
        i = argv.index("--tools")
        self.assertEqual(argv[i + 1], "")                         # no tools at all
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "")   # no user hooks/plugins/settings
        for flag in ("--restricted", "--strict-mcp-config", "--no-session-persistence"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--system-prompt") + 1], "SYS")

    def test_user_text_never_on_command_line(self):
        FakeRunner.calls, FakeRunner.result = [], (0, "ok", "")
        a, _ = make(provider="claude")
        a.scan()
        a.send('hi"; del C:\\* & echo')
        argv, stdin_text, _ = FakeRunner.calls[-1]
        self.assertFalse(any("del C" in x for x in argv))
        self.assertIn("del C", stdin_text)

    def test_find_claude_prefers_exe_next_to_npm_shim(self):
        shim = r"C:\Users\u\AppData\Roaming\npm\claude.CMD"
        exe = os.path.join(os.path.dirname(shim), "node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe")
        self.assertEqual(ai.find_claude(lambda n: shim, lambda p: p == exe), exe)
        self.assertEqual(ai.find_claude(lambda n: shim, lambda p: False), shim)
        self.assertIsNone(ai.find_claude(lambda n: None, lambda p: False))

    def test_find_claude_in_packaged_app_npm(self):
        # npm -g run from the Claude desktop app's terminal lands in the app's private LocalCache
        pkg = os.path.join(os.environ["LOCALAPPDATA"], "Packages", "AnthropicPBC.Claude_x", "LocalCache", "Roaming",
                           "npm", "node_modules", "@anthropic-ai", "claude-code", "bin")
        os.makedirs(pkg, exist_ok=True)
        exe = os.path.join(pkg, "claude.exe")
        open(exe, "wb").close()
        try:
            self.assertEqual(ai.packaged_npm_claude(), [exe])
            self.assertEqual(ai.find_claude(lambda n: None), exe)               # not on PATH, not in %APPDATA%\npm
        finally:
            os.remove(exe)

    def test_subprocess_env_drops_pyinstaller_vars(self):
        old = dict(os.environ)
        os.environ.update(_PYI_APPLICATION_HOME_DIR=r"C:\T\_MEI1", _PYI_ARCHIVE_FILE=r"C:\x\DeskCat.exe",
                          _PYI_PARENT_PROCESS_LEVEL="1", CLAUDECODE="1")
        try:
            env = ai._subprocess_env()
            self.assertFalse([k for k in env if k.startswith("_PYI_")])
            self.assertNotIn("CLAUDECODE", env)
            self.assertEqual(env["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        finally:
            os.environ.clear()
            os.environ.update(old)

    def test_status_parse(self):
        self.assertFalse(ai.parse_claude_status('{"loggedIn": false, "authMethod": "none"}'))
        self.assertTrue(ai.parse_claude_status('{"loggedIn": true}'))
        self.assertIsNone(ai.parse_claude_status("Usage: claude ..."))

    def test_error_words(self):
        msg, st = ai.claude_error(1, "", "Not logged in · Please run /login")
        self.assertEqual(st, ai.SIGNIN)
        self.assertIn("Sign in", msg)
        msg, st = ai.claude_error(1, "", "error: unknown option '--restricted'")
        self.assertIn("too old", msg)
        self.assertIsNone(st)
        msg, _ = ai.claude_error(2, "", "")
        self.assertIn("exit code 2", msg)


class Detection(unittest.TestCase):
    def test_claude_signed_out_and_in(self):
        p = ai.BY_ID["claude"]
        out = ai.detect_one(p, which=lambda n: r"C:\c\claude.exe", exists=lambda x: x == r"C:\c\claude.exe",
                            run=lambda argv: (1, '{"loggedIn": false}', ""))
        self.assertEqual(out["status"], ai.SIGNIN)
        out = ai.detect_one(p, which=lambda n: r"C:\c\claude.exe", exists=lambda x: x == r"C:\c\claude.exe",
                            run=lambda argv: (0, '{"loggedIn": true}', ""))
        self.assertEqual(out["status"], ai.READY)
        out = ai.detect_one(p, which=lambda n: None, exists=lambda x: False)
        self.assertEqual(out["status"], ai.MISSING)

    def test_local_server_states(self):
        p = ai.BY_ID["ollama"]
        self.assertEqual(ai.detect_one(p, models=lambda port: None, which=lambda n: None,
                                       exists=lambda x: False)["status"], ai.MISSING)
        st = ai.detect_one(p, models=lambda port: None, which=lambda n: r"C:\o\ollama.exe", exists=lambda x: False)
        self.assertEqual((st["status"], st["path"]), (ai.NOT_RUNNING, r"C:\o\ollama.exe"))
        self.assertEqual(ai.detect_one(p, models=lambda port: [])["status"], ai.NO_MODEL)
        st = ai.detect_one(p, models=lambda port: ["llama3.2:latest"])
        self.assertEqual((st["status"], st["model"]), (ai.READY, "llama3.2:latest"))

    def test_detect_never_raises(self):
        def boom(port):
            raise RuntimeError("x")
        self.assertEqual(ai.detect_one(ai.BY_ID["jan"], models=boom)["status"], ai.MISSING)

    def test_unconfirmed_clis_are_not_connectable(self):
        for pid in ("gemini", "codex"):
            st = ai.detect_one(ai.BY_ID[pid], which=lambda n: r"C:\x\%s.cmd" % n)
            self.assertEqual(st["status"], ai.UNSUPPORTED)
            st2 = ai.detect_one(ai.BY_ID[pid], which=lambda n: None)
            self.assertEqual(st2["status"], ai.UNSUPPORTED)             # no "Get it" for an app we can't use
            a, _ = make()
            a.results[pid] = st
            self.assertFalse(a.connect(pid))


class History(unittest.TestCase):
    def test_trim_keeps_newest_and_starts_on_user(self):
        msgs = [dict(role="user", text="a" * 50), dict(role="assistant", text="b" * 50),
                dict(role="user", text="c" * 50), dict(role="assistant", text="oops", error=True),
                dict(role="user", text="d")]
        out = ai.trim_history(msgs, limit=110)
        self.assertEqual([m["text"][0] for m in out], ["c", "d"])  # 'b' would not start on a user turn
        self.assertEqual(ai.trim_history([dict(role="user", text="x" * 999)], limit=10)[0]["text"], "x" * 999)

    def test_transcript(self):
        self.assertEqual(ai.transcript([dict(role="user", text="hi")]), "hi")
        t = ai.transcript([dict(role="user", text="q1"), dict(role="assistant", text="a1"), dict(role="user", text="q2")])
        self.assertIn("Me: q1", t)
        self.assertIn("You: a1", t)
        self.assertTrue(t.rstrip().endswith("Me: q2"))


class ChatFlow(unittest.TestCase):
    def setUp(self):
        FakeRunner.calls, FakeRunner.result = [], (0, "Purr. That's 360.\n", "")

    def test_connect_needs_ready(self):
        a, _ = make()
        self.assertFalse(a.connect("claude"))                     # not scanned yet
        a.scan()
        self.assertTrue(a.connect("claude"))
        self.assertEqual(a.snapshot()["connected_name"], "Claude Code")

    def test_send_and_reply(self):
        a, changes = make(provider="claude")
        a.scan()
        self.assertTrue(a.send("  what's 15% of 2400?  "))
        s = a.snapshot()
        self.assertEqual(s["state"], "idle")
        self.assertEqual([(m["role"], m["text"]) for m in s["messages"]],
                         [("user", "what's 15% of 2400?"), ("assistant", "Purr. That's 360.")])
        self.assertTrue(changes)
        self.assertIn(ai.SYSTEM_CAT, FakeRunner.calls[-1][0])

    def test_plain_voice(self):
        a, _ = make(provider="claude", cat_voice=False)
        a.scan()
        a.send("hi")
        self.assertIn(ai.SYSTEM_PLAIN, FakeRunner.calls[-1][0])

    def test_empty_and_unconnected(self):
        a, _ = make()
        self.assertFalse(a.send("   "))
        self.assertFalse(a.send("hi"))                            # nothing connected

    def test_error_reply_marks_signin(self):
        FakeRunner.result = (1, "", "Not logged in · Please run /login")
        a, _ = make(provider="claude")
        a.scan()
        a.send("hi")
        m = a.snapshot()["messages"][-1]
        self.assertTrue(m["error"])
        self.assertEqual(a.status("claude"), ai.SIGNIN)
        a.send("again")                                           # errors are not sent back as history
        self.assertNotIn("Not logged in", FakeRunner.calls[-1][1])

    def test_timeout_words(self):
        FakeRunner.result = TimeoutError()
        a, _ = make(provider="claude")
        a.scan()
        a.send("hi")
        self.assertIn("too long", a.snapshot()["messages"][-1]["text"])

    def test_new_chat_drops_late_reply(self):
        a, _ = make(provider="claude")
        a.scan()
        a._thread = True
        gate = threading.Event()

        class Slow(FakeRunner):
            def run(self, argv, stdin_text, **kw):
                gate.wait(5)
                return (0, "late", "")
        a._runner_factory = Slow
        a.send("hi")
        self.assertEqual(a.snapshot()["state"], "thinking")
        self.assertFalse(a.send("second"))                        # one question at a time
        a.new_chat()
        gate.set()
        for t in threading.enumerate():
            if t.name == "deskcat-ai":
                t.join(5)
        self.assertEqual(a.snapshot()["messages"], [])
        self.assertEqual(a.snapshot()["state"], "idle")

    def test_long_input_capped(self):
        a, _ = make(provider="claude")
        a.scan()
        a.send("x" * 10000)
        self.assertEqual(len(a.snapshot()["messages"][0]["text"]), ai.MAX_INPUT_CHARS)


class RealRunner(unittest.TestCase):
    """The real Runner with a real child process (python): stdin in, stdout out, no console window."""

    def test_round_trip_utf8(self):
        code, out, err = ai.Runner().run([sys.executable, "-c",
                                          "import sys; d=sys.stdin.buffer.read().decode('utf-8'); "
                                          "sys.stdout.buffer.write(('got:'+d).encode('utf-8'))"],
                                         "héllo 🐱", timeout=30)
        self.assertEqual((code, out), (0, "got:héllo 🐱"))

    def test_kill(self):
        r = ai.Runner()
        threading.Timer(0.5, r.kill).start()
        with self.assertRaises(InterruptedError):
            r.run([sys.executable, "-c", "import time; time.sleep(30)"], "", timeout=30)

    def test_timeout(self):
        with self.assertRaises(TimeoutError):
            ai.Runner().run([sys.executable, "-c", "import time; time.sleep(30)"], "", timeout=0.5)


class _Handler(BaseHTTPRequestHandler):
    models = ["llama3.2:latest", "nomic-embed-text"]
    seen = []

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/v1/models":
            self._send(200, {"data": [{"id": m} for m in _Handler.models]})
        else:
            self._send(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Handler.seen.append(body)
        if body["model"] == "broken":
            self._send(500, {"error": {"message": "model failed to load"}})
            return
        last = body["messages"][-1]["content"]
        self._send(200, {"choices": [{"message": {"role": "assistant", "content": "echo: " + last}}]})


class LocalServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_models_skip_embeddings(self):
        self.assertEqual(ai.list_models(self.port), ["llama3.2:latest"])

    def test_nothing_on_port(self):
        s = __import__("socket").socket()
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
        s.close()
        self.assertIsNone(ai.list_models(free, timeout=0.5))

    def test_only_localhost(self):
        with self.assertRaises(ValueError):
            ai._http_json("http://example.com:11434/v1/models")

    def test_chat_through_assistant(self):
        old = ai.BY_ID["ollama"]["port"]
        ai.BY_ID["ollama"]["port"] = self.port
        try:
            a = ai.Assistant(lambda: None, thread=False,
                             detect=lambda p: ai.detect_one(p) if p["id"] == "ollama" else
                             dict(id=p["id"], name=p["name"], status=ai.MISSING, detail="", model=None, path=None))
            a.scan()
            self.assertEqual(a.status("ollama"), ai.READY)
            self.assertTrue(a.connect("ollama"))
            a.send("first")
            a.send("second")
            msgs = a.snapshot()["messages"]
            self.assertEqual(msgs[-1]["text"], "echo: second")
            sent = _Handler.seen[-1]
            self.assertEqual(sent["model"], "llama3.2:latest")
            self.assertEqual(sent["messages"][0]["role"], "system")
            self.assertEqual([m["content"] for m in sent["messages"][1:]], ["first", "echo: first", "second"])
            a.results["ollama"]["model"] = "broken"
            a.send("third")
            self.assertTrue(a.snapshot()["messages"][-1]["error"])
            self.assertIn("model failed to load", a.snapshot()["messages"][-1]["text"])
        finally:
            ai.BY_ID["ollama"]["port"] = old


if __name__ == "__main__":
    unittest.main()
