"""Updater: version compare, release parsing, check/install state machine, checksum refusal.

No network: fetch/download/launcher are fakes. Runs the workers synchronously (thread=False)."""
import hashlib
import os
import tempfile
import unittest

from tests import helpers  # noqa: F401  (isolated APPDATA, hidden windows)
from deskcat import updater

PAYLOAD = b"MZ fake installer bytes " * 1000
SHA = hashlib.sha256(PAYLOAD).hexdigest()


def release(tag="v1.2.0", sha=SHA, name=updater.ASSET_NAME, body="- New: updates\n- Fix: things"):
    return {"tag_name": tag, "body": body,
            "assets": [{"name": "DeskCat-1.2.0-windows-x64.exe", "size": 5, "digest": "sha256:00",
                        "browser_download_url": "https://github.com/x/portable.exe"},
                       {"name": name, "size": len(PAYLOAD), "digest": "sha256:" + sha,
                        "browser_download_url": "https://github.com/al-nezad/desk-cat/releases/download/%s/%s"
                        % (tag, name)}]}


class Versions(unittest.TestCase):
    def test_parse_and_compare(self):
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(updater.parse_version("1.1-dev"), (1, 1))
        self.assertTrue(updater.is_newer("v1.1.2", "1.1.1"))
        self.assertTrue(updater.is_newer("1.2", "1.1.9"))
        self.assertFalse(updater.is_newer("v1.1.1", "1.1.1"))
        self.assertFalse(updater.is_newer("1.1", "1.1.0"))
        self.assertFalse(updater.is_newer("", "1.0.0"))

    def test_only_github_hosts(self):
        self.assertTrue(updater._host_ok("https://github.com/a/b"))
        self.assertTrue(updater._host_ok("https://release-assets.githubusercontent.com/x"))
        self.assertFalse(updater._host_ok("http://github.com/a"))              # no plain http
        self.assertFalse(updater._host_ok("https://github.com.evil.example/a"))
        self.assertFalse(updater._host_ok("https://example.com/DeskCat-Setup.exe"))


class ReleaseInfo(unittest.TestCase):
    def test_picks_the_installer_asset(self):
        r = updater.release_info(release(), "1.1.1")
        self.assertEqual((r["latest"], r["sha256"], r["size"], r["newer"]), ("1.2.0", SHA, len(PAYLOAD), True))
        self.assertTrue(r["url"].endswith("/DeskCat-Setup.exe"))
        self.assertIn("updates", r["notes"])

    def test_missing_installer_or_checksum(self):
        with self.assertRaises(ValueError):
            updater.release_info(release(name="Other.exe"), "1.1.1")
        data = release()
        data["assets"][1]["digest"] = ""
        with self.assertRaises(ValueError):
            updater.release_info(data, "1.1.1")


class StateMachine(unittest.TestCase):
    def make(self, data=None, supported=True, payload=PAYLOAD, fail=None):
        self.changes, self.launched = 0, []
        self.tmp = tempfile.mkdtemp(prefix="deskcat_upd_")

        def fetch():
            if fail:
                raise fail
            return data or release()

        def fetch_file(url, dest, size, progress):
            with open(dest, "wb") as f:
                f.write(payload)
            progress(0.5)
            progress(1.0)
            return hashlib.sha256(payload).hexdigest()

        def bump():
            self.changes += 1
        return updater.Updater("1.1.1", supported, bump, fetch=fetch, fetch_file=fetch_file,
                               launcher=self.launched.append, tempdir=self.tmp, thread=False, clock=lambda: 1000.0)

    def test_up_to_date(self):
        u = self.make(release(tag="v1.1.1"))
        self.assertTrue(u.check())
        info = u.snapshot()
        self.assertEqual((info["state"], info["latest"], info["checked_at"]), ("none", "1.1.1", 1000.0))
        self.assertFalse(u.install())                     # nothing newer: no download

    def test_available_download_verify_launch(self):
        u = self.make()
        u.check()
        self.assertEqual(u.snapshot()["state"], "available")
        self.assertTrue(u.install())
        info = u.snapshot()
        self.assertEqual((info["state"], info["progress"]), ("installing", 1.0))
        self.assertTrue(os.path.isfile(u.installer))
        self.assertTrue(u.launch())
        self.assertEqual(self.launched, [u.installer])
        self.assertGreaterEqual(self.changes, 4)

    def test_checksum_mismatch_refuses_and_deletes(self):
        u = self.make(payload=b"tampered")
        u.check()
        u.install()
        info = u.snapshot()
        self.assertEqual(info["state"], "error")
        self.assertIn("damaged", info["error"])
        self.assertEqual(os.listdir(self.tmp), [])
        self.assertFalse(u.launch())

    def test_network_error_is_friendly(self):
        u = self.make(fail=OSError("getaddrinfo failed"))
        u.check()
        info = u.snapshot()
        self.assertEqual(info["state"], "error")
        self.assertIn("internet", info["error"])

    def test_source_checkout_cannot_install(self):
        u = self.make(supported=False)
        u.check()
        self.assertEqual(u.snapshot()["state"], "available")
        self.assertFalse(u.install())

    def test_due_once_a_day(self):
        u = self.make()
        self.assertTrue(u.due(None, True))
        self.assertFalse(u.due(1000.0 - 3600, True))
        self.assertTrue(u.due(1000.0 - updater.CHECK_EVERY_S, True))
        self.assertFalse(u.due(None, False))              # automatic checks turned off


class AppWiring(unittest.TestCase):
    def test_controller_exposes_update_info(self):
        app = helpers.make_app()
        try:
            info = app.update_info()
            for k in ("state", "current", "latest", "notes", "progress", "error", "supported", "auto"):
                self.assertIn(k, info)
            self.assertFalse(info["supported"])           # tests run from source
            app.set_settings(update_check=False)
            self.assertFalse(app.update_info()["auto"])
        finally:
            helpers.close_app(app)


class Cache(unittest.TestCase):
    def test_default_download_goes_to_cache_folder(self):
        u = updater.Updater("1.0.0", True, lambda: None, fetch=lambda: release(),
                            fetch_file=lambda url, dest, size, cb: open(dest, "wb").write(PAYLOAD) and SHA,
                            launcher=lambda p: None, thread=False)
        u.check()
        u.install()
        try:
            self.assertEqual(os.path.dirname(u.installer), updater.cache_dir())
            self.assertTrue(updater.cache_dir().startswith(os.environ["LOCALAPPDATA"]))   # isolated by helpers
            self.assertIn(os.path.join("DeskCat", "cache"), updater.cache_dir())
        finally:
            updater.clean_cache([updater.cache_dir()])

    def test_clean_cache_removes_only_installers(self):
        d = tempfile.mkdtemp()
        for name in ("DeskCat-Setup-1.1.3.exe", "DeskCat-Setup-1.2.0.exe", "DeskCat-update.log", "other.exe"):
            open(os.path.join(d, name), "wb").close()
        self.assertEqual(updater.clean_cache([d]), 2)
        self.assertEqual(sorted(os.listdir(d)), ["DeskCat-update.log", "other.exe"])
        self.assertEqual(updater.clean_cache([os.path.join(d, "missing")]), 0)

    def test_old_download_cleared_before_new_one(self):
        d = tempfile.mkdtemp()
        open(os.path.join(d, "DeskCat-Setup-1.1.9.exe"), "wb").close()
        u = updater.Updater("1.0.0", True, lambda: None, fetch=lambda: release(),
                            fetch_file=lambda url, dest, size, cb: open(dest, "wb").write(PAYLOAD) and SHA,
                            launcher=lambda p: None, tempdir=d, thread=False)
        u.check()
        u.install()
        self.assertEqual(os.listdir(d), ["DeskCat-Setup-1.2.0.exe"])


class RealLaunch(unittest.TestCase):
    """launch_installer really starts the program, with its arguments intact, from a folder with spaces.
    (v1.1.2/v1.1.3 built a cmd.exe line whose \\" quoting cmd can't read: the setup never started.)"""

    def test_installer_actually_starts(self):
        d = os.path.join(tempfile.mkdtemp(), "dir with spaces & more")
        os.makedirs(d)
        fake = os.path.join(d, "fake setup.cmd")
        with open(fake, "w") as f:
            f.write('@echo off\r\necho %* > "%~dp0ran.txt"\r\n')
        p = updater.launch_installer(fake)
        p.wait(30)
        ran = os.path.join(d, "ran.txt")
        self.assertTrue(os.path.exists(ran), "the installer was not started")
        args = open(ran).read()
        for a in updater.INSTALL_ARGS + [updater.WAIT_ARG, "/LOG="]:
            self.assertIn(a, args)

    def test_argv_shape(self):
        argv = updater.install_argv(r"C:\t\DeskCat-Setup-1.2.0.exe")
        self.assertEqual(argv[0], r"C:\t\DeskCat-Setup-1.2.0.exe")
        self.assertIn("/DESKCATWAIT", argv)
        self.assertIn(r"/LOG=C:\t\DeskCat-update.log", argv)

    def test_odd_tag_cannot_shape_the_file_name(self):
        u = updater.Updater("1.0.0", True, lambda: None, fetch=lambda: release(tag='v9.9.9" & calc'),
                            fetch_file=lambda url, dest, size, cb: open(dest, "wb").write(PAYLOAD) and SHA,
                            launcher=lambda p: None, tempdir=tempfile.mkdtemp(), thread=False)
        u.check()
        u.install()
        self.assertEqual(os.path.basename(u.installer), "DeskCat-Setup-9.9.9calc.exe")


if __name__ == "__main__":
    unittest.main()
