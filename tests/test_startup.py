"""Unit tests for deskcat/startup.py. APPDATA points to a temp dir before import, so STARTUP_LNK is inside it;
every test also passes or patches its own temp .lnk path. The real Startup shortcut is checked unchanged.
Run: python -m unittest discover -s tests -t .
"""
import os
import shutil
import sys
import tempfile
import threading
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_REAL_APPDATA = os.path.join(os.environ.get("USERPROFILE", ""), "AppData", "Roaming")   # other tests may have redirected APPDATA
REAL_STARTUP_LNK = os.path.join(_REAL_APPDATA, r"Microsoft\Windows\Start Menu\Programs\Startup\Desk Cat.lnk")
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="deskcat_starttest_env_")    # before any app import
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from deskcat import startup  # noqa: E402

TMP = os.path.join(tempfile.gettempdir(), "deskcat_starttest_%d" % os.getpid())


def _stat(path):
    try:
        st = os.stat(path)
        return st.st_size, st.st_mtime_ns
    except OSError:
        return None


class TestStartup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.real_before = _stat(REAL_STARTUP_LNK)                               # read-only snapshot

    @classmethod
    def tearDownClass(cls):
        assert _stat(REAL_STARTUP_LNK) == cls.real_before, "the real Startup shortcut changed"

    def setUp(self):
        os.makedirs(TMP, exist_ok=True)
        self.lnk = os.path.join(TMP, "Desk Cat test.lnk")
        self.saved_default = startup.STARTUP_LNK
        self.assertNotEqual(os.path.normcase(self.saved_default), os.path.normcase(REAL_STARTUP_LNK))
        startup.STARTUP_LNK = os.path.join(TMP, "guard-default-path.lnk")      # a default-path call stays in _tmp
        self.entry = os.path.join(TMP, "dir with spaces & 'quotes' $x", "desk_cat.pyw")
        os.makedirs(os.path.dirname(self.entry), exist_ok=True)
        open(self.entry, "w").close()

    def tearDown(self):
        startup.STARTUP_LNK = self.saved_default
        shutil.rmtree(TMP, ignore_errors=True)

    def test_powershell_full_path(self):
        ps = startup.powershell_exe()
        self.assertTrue(os.path.isabs(ps))
        self.assertTrue(ps.lower().endswith(r"system32\windowspowershell\v1.0\powershell.exe"))
        self.assertTrue(os.path.exists(ps))

    def test_spec_frozen(self):
        exe = os.path.join(TMP, "app dir", "DeskCat.exe")
        self.assertEqual(startup.shortcut_spec("ignored", frozen=True, executable=exe),
                         (exe, "", os.path.dirname(exe)))

    def test_spec_source(self):
        tgt, arg, wd = startup.shortcut_spec(self.entry, frozen=False)
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        self.assertEqual(tgt, pyw if os.path.exists(pyw) else os.path.abspath(sys.executable))
        self.assertEqual(arg, '"%s"' % self.entry)
        self.assertEqual(wd, os.path.dirname(self.entry))

    def test_create_read_remove_source(self):
        self.assertEqual(startup.apply(True, self.entry, lnk=self.lnk, frozen=False), (True, None))
        self.assertTrue(startup.is_enabled(self.lnk))
        self.assertEqual(startup.read_shortcut(self.lnk), startup.shortcut_spec(self.entry, frozen=False))
        self.assertTrue(startup.is_current(self.entry, lnk=self.lnk, frozen=False))
        self.assertEqual(startup.apply(False, self.entry, lnk=self.lnk), (True, None))
        self.assertFalse(startup.is_enabled(self.lnk))
        self.assertEqual(startup.apply(False, self.entry, lnk=self.lnk), (True, None))      # idempotent

    def test_create_frozen_and_detect_moved_exe(self):
        exe = os.path.join(TMP, "app dir", "DeskCat.exe")
        os.makedirs(os.path.dirname(exe), exist_ok=True)
        open(exe, "wb").close()
        self.assertEqual(startup.apply(True, "x", lnk=self.lnk, frozen=True, executable=exe), (True, None))
        tgt, arg, wd = startup.read_shortcut(self.lnk)
        self.assertEqual(arg, "")
        self.assertTrue(startup.same_path(tgt, exe), (tgt, exe))                  # 8.3 names on CI runners
        self.assertTrue(startup.same_path(wd, os.path.dirname(exe)), (wd, exe))
        moved = os.path.join(TMP, "elsewhere", "DeskCat.exe")
        self.assertFalse(startup.is_current("x", lnk=self.lnk, frozen=True, executable=moved))
        self.assertTrue(startup.is_current("x", lnk=self.lnk, frozen=True, executable=exe))

    def test_async_reports_on_worker_thread(self):
        got, done_evt = [], threading.Event()

        def done(ok, err):
            got.append((ok, err, threading.get_ident()))
            done_evt.set()

        t = startup.set_enabled_async(True, done, entry=self.entry, lnk=self.lnk, frozen=False)
        self.assertTrue(done_evt.wait(30))
        t.join(5)
        ok, err, tid = got[0]
        self.assertEqual((ok, err), (True, None))
        self.assertNotEqual(tid, threading.get_ident())
        self.assertTrue(startup.is_enabled(self.lnk))

    def test_sync_api_v102(self):
        startup.STARTUP_LNK = self.lnk                                          # temp path (see setUp guard)
        self.assertFalse(startup.is_enabled())
        self.assertTrue(startup.set_enabled(True))
        tgt, arg, wd = startup.read_shortcut()
        self.assertEqual((arg, wd), ('"%s"' % startup.ENTRY, os.path.dirname(startup.ENTRY)))
        self.assertFalse(startup.set_enabled(False))
        self.assertFalse(startup.is_enabled())

    def test_startup_dir_resolution(self):
        roaming = os.path.join("C:" + os.sep, "Users", "u", "AppData", "Roaming")
        redirected = os.path.join("D:" + os.sep, "Redirected", "Startup")
        folders = {bytes(startup.win32.FOLDERID_RoamingAppData): roaming,
                   bytes(startup.win32.FOLDERID_Startup): redirected}

        def known(f):
            return folders.get(bytes(f))

        def nothing(f):
            return None

        rel = os.path.join("Microsoft", "Windows", "Start Menu", "Programs", "Startup")
        iso = os.path.join("E:" + os.sep, "tmp", "iso")
        # real APPDATA: the shell's Startup folder wins (honours a redirected Startup folder)
        self.assertEqual(startup.startup_dir({"APPDATA": roaming}, known), redirected)
        # APPDATA redirected for this process (test harness): follow it, as config.CFG does
        self.assertEqual(startup.startup_dir({"APPDATA": iso}, known), os.path.join(iso, rel))
        # APPDATA unset or relative (QA F5): never a relative path
        self.assertEqual(startup.startup_dir({}, known), redirected)
        self.assertEqual(startup.startup_dir({"APPDATA": "relative"}, known), redirected)
        self.assertEqual(startup.startup_dir({"APPDATA": iso}, nothing), os.path.join(iso, rel))
        fallback = startup.startup_dir({}, nothing)                              # ~\AppData\Roaming\...
        self.assertTrue(fallback == "" or os.path.isabs(fallback), fallback)
        self.assertTrue(os.path.isabs(self.saved_default))                       # the module-level STARTUP_LNK
        self.assertEqual(os.path.basename(self.saved_default), "Desk Cat.lnk")

    def test_relative_or_unknown_lnk_is_refused(self):
        for bad in ("", "Desk Cat.lnk"):
            startup.STARTUP_LNK = bad
            ok, err = startup.apply(True, self.entry, frozen=False)
            self.assertFalse(ok)
            self.assertIn("could not be resolved", err)
        self.assertFalse(os.path.exists("Desk Cat.lnk"))

    def test_missing_powershell_fails_cleanly(self):
        real = startup.powershell_exe
        startup.powershell_exe = lambda: os.path.join(TMP, "nope", "powershell.exe")
        try:
            ok, err = startup.apply(True, self.entry, lnk=self.lnk, frozen=False)
        finally:
            startup.powershell_exe = real
        self.assertFalse(ok)
        self.assertIn("powershell.exe not found", err)
        self.assertFalse(startup.is_enabled(self.lnk))

    def test_bad_target_folder_reports_error(self):
        bad = os.path.join(TMP, "no such dir", "x.lnk")                          # Save() fails
        ok, err = startup.apply(True, self.entry, lnk=bad, frozen=False)
        self.assertFalse(ok)
        self.assertTrue(err)


if __name__ == "__main__":
    unittest.main(verbosity=2)
