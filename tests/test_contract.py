"""Bench compatibility contract (report 07 section 4.4).

* ContractCheckScript: runs desk_cat_dev/bench/contract_check.py (Architecture) on this repo in a child
  process with every Tk window withdrawn; skipped when desk_cat_dev is not present (CI).
* EntryContract: an in-repo mirror of the essentials, so CI (which has no desk_cat_dev) still guards
  the names the bench tools patch and read.
"""
import importlib.util
import os
import re
import subprocess
import sys
import unittest
from importlib.machinery import SourceFileLoader

from tests import helpers
import deskcat.config as config  # noqa: E402
import deskcat.contracts as contracts  # noqa: E402
import deskcat.startup as startup  # noqa: E402

CONTRACT_CHECK = os.path.join(helpers.DEV_DIR, "bench", "contract_check.py")
ENTRY = os.path.join(helpers.REPO, "desk_cat.pyw")

# contract_check.py is run unchanged; only tkinter is patched first so no window is ever mapped
_HIDDEN_RUNNER = """\
import runpy, sys, tkinter
class Tk(tkinter.Tk):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw); self.withdraw()
class Toplevel(tkinter.Toplevel):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw); self.withdraw()
tkinter.Tk, tkinter.Toplevel = Tk, Toplevel
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


@unittest.skipUnless(os.path.exists(CONTRACT_CHECK), "desk_cat_dev/bench/contract_check.py not available")
class ContractCheckScript(unittest.TestCase):
    def test_contract_check_has_no_fail(self):
        tmp = os.path.join(helpers.TEMP_ROOT, "contract_tmp")      # its mkdtemp dirs die with TEMP_ROOT
        os.makedirs(tmp, exist_ok=True)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", TEMP=tmp, TMP=tmp)
        p = subprocess.run([sys.executable, "-c", _HIDDEN_RUNNER, CONTRACT_CHECK, helpers.REPO], env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        out = p.stdout + p.stderr
        summary = re.search(r"(\d+) pass, (\d+) warn, (\d+) fail", out)
        detail = "\n".join(ln for ln in out.splitlines() if ln.startswith(("FAIL", "WARN", "contract_check")))
        self.assertEqual(p.returncode, 0, f"contract_check exit {p.returncode}\n{detail or out[-3000:]}")
        self.assertIsNotNone(summary, out[-2000:])
        self.assertEqual(summary.group(3), "0", detail)
        if summary.group(2) != "0":
            sys.stderr.write(f"\n[contract] {summary.group(0)}\n{detail}\n")


class EntryContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dc = _load(ENTRY)

    def test_entry_file_and_main_guard(self):
        with open(ENTRY, encoding="utf-8") as f:
            src = f.read()
        self.assertIn('if __name__ == "__main__":', src)
        pkg = os.path.join(helpers.REPO, "deskcat")
        for name in sorted(os.listdir(pkg)):                 # the mutex name may live in deskcat.win32
            if name.endswith(".py"):
                with open(os.path.join(pkg, name), encoding="utf-8") as f:
                    src += f.read()
        self.assertIn("DeskCat.SingleInstance", src, "single-instance mutex name changed")

    def test_module_names_bench_tools_use(self):
        dc = self.dc
        for name in ("DeskCat", "SIZES", "COAT_NAMES", "winmm", "LayeredWindow", "CFG", "CFG_DIR",
                     "STARTUP_LNK", "main"):
            self.assertTrue(hasattr(dc, name), name)
        self.assertIsInstance(dc.SIZES, dict)
        self.assertIsInstance(dc.COAT_NAMES, dict)
        self.assertTrue(hasattr(dc.winmm, "timeBeginPeriod") and hasattr(dc.winmm, "timeEndPeriod"))

    def test_settings_and_startup_paths_are_isolated(self):
        root = os.path.abspath(helpers.TEMP_ROOT)
        for p in (config.CFG, config.CFG_DIR, startup.STARTUP_LNK, self.dc.CFG):
            self.assertTrue(os.path.abspath(p).startswith(root), p)

    def test_app_facade(self):
        with helpers.headless_app(settings=None) as app:
            for m in ("tick", "poll", "state", "render", "signature", "draw_frame", "animating", "set_active",
                      "quit", "save", "win_size", "to_reel"):
                self.assertTrue(callable(getattr(app, m, None)), m)
            for a in ("last_input", "last_move", "last_key", "k", "cfg", "click_t", "taps", "active", "cache",
                      "x", "y"):
                self.assertTrue(hasattr(app, a), a)
            S = app.state(1000.0)
            self.assertEqual(set(S), set(contracts.FrameState.__annotations__))
            img = app.render(S, 1000.0)
            self.assertEqual(img.mode, "RGBA")
            self.assertEqual(img.size, app.win_size())
            crit = app.critter
            for a in ("mode", "sig", "face", "ph", "shown", "win", "hwnd"):
                self.assertTrue(hasattr(crit, a), a)
            crit.sig = None
            self.assertTrue(crit.draw(0.05))
            self.assertEqual(len(crit.win.show.calls), 1)

    def test_instance_seams_are_looked_up_at_call_time(self):
        with helpers.headless_app(settings=None) as app:
            seen = []
            real_render = app.render
            app.render = lambda S, now: seen.append("render") or real_render(S, now)
            app.state = (lambda real: lambda now: seen.append("state") or real(now))(app.state)
            app.draw_frame(1000.0)
            self.assertEqual(seen, ["state", "render"])
            self.assertEqual(len(app.win.show.calls), 1)


def _load(path):
    """Load desk_cat.pyw like the bench tools (it re-uses the already-imported deskcat package)."""
    loader = SourceFileLoader("dc_contract_test", path)
    spec = importlib.util.spec_from_file_location("dc_contract_test", path, loader=loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


if __name__ == "__main__":
    unittest.main()
