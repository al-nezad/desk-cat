"""QA Phase 5 finding F4 for deskcat/config.py:
(a) stale `settings.*.tmp` files left by a crash during a save are removed on load (only that pattern, only
    when older than STALE_TMP_AGE, only in CFG_DIR);
(b) os.replace is retried on PermissionError (antivirus / indexer lock) for at most 0.2 s before save_cfg
    returns False.
Every test uses its own temp settings folder; the user's settings are never touched.
"""
import json
import os
import stat
import time
import unittest
from unittest import mock

from tests.test_config import CfgCase, config


class StaleTemps(CfgCase):
    def make(self, name, age, data=b"{}"):
        os.makedirs(self.cfg_dir, exist_ok=True)
        p = os.path.join(self.cfg_dir, name)
        with open(p, "wb") as f:
            f.write(data)
        t = time.time() - age
        os.utime(p, (t, t))
        return p

    def test_old_temps_removed_on_load_others_kept(self):
        self.make("settings.json", 0, json.dumps({"coat": "luna"}).encode())
        old1 = self.make("settings.ab12cd.tmp", 3600)
        old2 = self.make("settings.zz.tmp", config.STALE_TMP_AGE + 5)
        fresh = self.make("settings.new1.tmp", 5)                       # maybe a save in progress: kept
        keep = [self.make("settings.json.bad-20261203-120000", 3600), self.make("other.tmp", 3600),
                self.make("settings.tmp.txt", 3600), self.make("notes.settings.tmp", 3600)]
        cfg = config.load_cfg()
        self.assertEqual(cfg["coat"], "luna")
        self.assertFalse(os.path.exists(old1))
        self.assertFalse(os.path.exists(old2))
        self.assertTrue(os.path.exists(fresh))
        for p in keep:
            self.assertTrue(os.path.exists(p), p)
        self.assertTrue(os.path.exists(self.cfg_path))

    def test_cleanup_also_runs_without_a_settings_file(self):
        old = self.make("settings.x.tmp", 3600)
        cfg = config.load_cfg()
        self.assertTrue(cfg["first_run"])
        self.assertFalse(os.path.exists(old))

    def test_missing_folder_is_not_created(self):
        config.load_cfg()
        self.assertFalse(os.path.exists(self.cfg_dir))

    def test_directories_are_never_removed(self):
        os.makedirs(os.path.join(self.cfg_dir, "settings.dir.tmp"))
        t = time.time() - 3600
        os.utime(os.path.join(self.cfg_dir, "settings.dir.tmp"), (t, t))
        config.load_cfg()
        self.assertTrue(os.path.isdir(os.path.join(self.cfg_dir, "settings.dir.tmp")))

    def test_undeletable_temp_never_raises(self):
        old = self.make("settings.ro.tmp", 3600)
        with mock.patch.object(config.os, "remove", side_effect=PermissionError(5, "locked")):
            cfg = config.load_cfg()
        self.assertEqual(cfg["coat"], "pepper")
        self.assertTrue(os.path.exists(old))

    def test_unreadable_folder_never_raises(self):
        with mock.patch.object(config.os, "scandir", side_effect=PermissionError(5, "denied")):
            self.assertEqual(config._remove_stale_temps(self.cfg_dir), 0)
            self.assertEqual(config.load_cfg()["coat"], "pepper")

    def test_a_crash_mid_save_leaves_a_temp_that_the_next_load_removes(self):
        self.assertTrue(config.save_cfg({"coat": "luna"}))
        real_replace = os.replace
        with mock.patch.object(config.os, "replace", side_effect=SystemExit("power loss")), \
                mock.patch.object(config.os, "remove"):                # the crash: no cleanup runs
            with self.assertRaises(SystemExit):
                config.save_cfg({"coat": "gold"})
        temps = [f for f in self.files() if f.startswith("settings.") and f.endswith(".tmp")]
        self.assertEqual(len(temps), 1)
        p = os.path.join(self.cfg_dir, temps[0])
        t = time.time() - 3600
        os.utime(p, (t, t))
        self.assertIs(os.replace, real_replace)
        self.assertEqual(config.load_cfg()["coat"], "luna")             # the old file survived the crash
        self.assertEqual(self.files(), ["settings.json"])


class ReplaceRetry(CfgCase):
    def setUp(self):
        super().setUp()
        self.sleeps = []
        p = mock.patch.object(config, "_sleep", side_effect=self.sleeps.append)
        p.start()
        self.addCleanup(p.stop)

    def test_retry_budget_is_at_most_200_ms(self):
        self.assertLessEqual(sum(config.REPLACE_RETRY_DELAYS), 0.2 + 1e-9)

    def test_transient_lock_succeeds(self):
        self.assertTrue(config.save_cfg({"coat": "luna"}))
        real = os.replace
        calls = []

        def flaky(src, dst):
            calls.append(1)
            if len(calls) <= 2:
                raise PermissionError(5, "locked by scanner")
            return real(src, dst)

        with mock.patch.object(config.os, "replace", side_effect=flaky):
            self.assertIs(config.save_cfg({"coat": "gold"}), True)
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.sleeps, list(config.REPLACE_RETRY_DELAYS[:2]))
        self.assertEqual(config.load_cfg()["coat"], "gold")
        self.assertEqual(self.files(), ["settings.json"])

    def test_persistent_lock_gives_up_after_budget(self):
        self.assertTrue(config.save_cfg({"coat": "luna"}))
        with mock.patch.object(config.os, "replace", side_effect=PermissionError(5, "locked")) as rep:
            self.assertIs(config.save_cfg({"coat": "gold"}), False)
        self.assertEqual(rep.call_count, len(config.REPLACE_RETRY_DELAYS) + 1)
        self.assertEqual(self.sleeps, list(config.REPLACE_RETRY_DELAYS))
        self.assertLessEqual(sum(self.sleeps), 0.2 + 1e-9)
        self.assertEqual(config.load_cfg()["coat"], "luna")
        self.assertEqual(self.files(), ["settings.json"])                # temp cleaned up

    def test_other_errors_are_not_retried(self):
        self.assertTrue(config.save_cfg({"coat": "luna"}))
        with mock.patch.object(config.os, "replace", side_effect=OSError(28, "disk full")) as rep:
            self.assertIs(config.save_cfg({"coat": "gold"}), False)
        self.assertEqual(rep.call_count, 1)
        self.assertEqual(self.sleeps, [])

    def test_real_read_only_target_takes_at_most_the_budget(self):
        self.sleeps_real = []
        self.assertTrue(config.save_cfg({"coat": "luna"}))
        os.chmod(self.cfg_path, stat.S_IREAD)
        try:
            with mock.patch.object(config, "_sleep", side_effect=time.sleep):
                t0 = time.perf_counter()
                ok = config.save_cfg({"coat": "gold"})
                took = time.perf_counter() - t0
        finally:
            os.chmod(self.cfg_path, stat.S_IWRITE | stat.S_IREAD)
        self.assertIs(ok, False)
        self.assertLess(took, 1.0)                                       # 0.2 s of sleeps + the write itself
        self.assertEqual(config.load_cfg()["coat"], "luna")
        self.assertEqual(self.files(), ["settings.json"])


if __name__ == "__main__":
    unittest.main()
