"""Tests for deskcat/config.py (settings schema v2, validation, corrupt-file handling, atomic save).

Every test points config.CFG_DIR / config.CFG at its own temp dir; the user's settings are never touched.
Run: python -m unittest discover -s tests -t .   (or python -m unittest tests.test_config)
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="deskcat_cfgtest_env_")      # before any app import
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from deskcat import config  # noqa: E402

V1_DEFAULTS = dict(coat="pepper", size="Normal", desk="classic", letters=True, green=False, x=None, y=None,
                   nap_after=45)


class CfgCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="deskcat_cfgtest_")
        self.cfg_dir = os.path.join(self.dir, "DeskCat")
        self.cfg_path = os.path.join(self.cfg_dir, "settings.json")
        for name, val in (("CFG_DIR", self.cfg_dir), ("CFG", self.cfg_path)):
            p = mock.patch.object(config, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        for root, dirs, files in os.walk(self.dir):
            for f in files:
                try:
                    os.chmod(os.path.join(root, f), stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def write_raw(self, data: bytes):
        os.makedirs(self.cfg_dir, exist_ok=True)
        with open(self.cfg_path, "wb") as f:
            f.write(data)

    def write_json(self, obj, encoding="utf-8"):
        self.write_raw(json.dumps(obj).encode(encoding))

    def files(self):
        return sorted(os.listdir(self.cfg_dir)) if os.path.isdir(self.cfg_dir) else []

    def assertValid(self, cfg):
        self.assertTrue(set(config.DEFAULTS) <= set(cfg))
        self.assertIn(cfg["coat"], config.COAT_NAMES)
        self.assertIn(cfg["size"], config.SIZES)
        self.assertIn(cfg["desk"], ("classic", "mint", "navy", "pink"))
        for k in ("letters", "green", "paused", "first_run"):
            self.assertIs(type(cfg[k]), bool, k)
        self.assertTrue((cfg["x"] is None) == (cfg["y"] is None))
        if cfg["x"] is not None:
            self.assertIs(type(cfg["x"]), int)
            self.assertIs(type(cfg["y"]), int)
        self.assertIs(type(cfg["nap_after"]), int)
        self.assertTrue(config.NAP_MIN <= cfg["nap_after"] <= config.NAP_MAX)
        self.assertIn(cfg["input_backend"], ("raw", "poll"))
        self.assertTrue(cfg["hidden_until"] is None or cfg["hidden_until"] == -1 or isinstance(cfg["hidden_until"], float))
        self.assertIs(type(cfg["schema"]), int)


class PublicApi(CfgCase):
    def test_names_and_v1_values_unchanged(self):
        for n in ("CFG_DIR", "CFG", "DEFAULTS", "SIZES", "COAT_NAMES", "load_cfg", "save_cfg"):
            self.assertTrue(hasattr(config, n), n)
        self.assertEqual(config.SIZES, {"Big": 0.35, "Normal": 0.24, "Small": 0.18, "Mini": 0.13})
        self.assertEqual(len(config.COAT_NAMES), 8)
        for k, v in V1_DEFAULTS.items():
            self.assertEqual(config.DEFAULTS[k], v, k)
        self.assertEqual(config.DEFAULTS["schema"], 2)
        self.assertEqual(config.DEFAULTS["input_backend"], "poll")

    def test_import_has_no_side_effects(self):
        env = dict(os.environ, APPDATA=os.path.join(self.dir, "fresh"))
        os.makedirs(env["APPDATA"])
        r = subprocess.run([sys.executable, "-B", "-c", "import deskcat.config as c; print(c.CFG)"],
                           cwd=_ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.strip().startswith(env["APPDATA"]))
        self.assertEqual(os.listdir(env["APPDATA"]), [])


class Load(CfgCase):
    def test_missing_file_gives_defaults_first_run_and_creates_nothing(self):
        cfg = config.load_cfg()
        self.assertValid(cfg)
        self.assertEqual(cfg, config.DEFAULTS)
        self.assertTrue(cfg["first_run"])
        self.assertFalse(os.path.exists(self.cfg_dir))

    def test_returns_fresh_dict_each_time(self):
        a = config.load_cfg()
        a["coat"] = "luna"
        self.assertEqual(config.load_cfg()["coat"], "pepper")
        self.assertEqual(config.DEFAULTS["coat"], "pepper")

    def test_v1_file_migrates(self):
        self.write_json(dict(V1_DEFAULTS, coat="calico", size="Big", x=100, y=200, nap_after=60))
        cfg = config.load_cfg()
        self.assertValid(cfg)
        self.assertEqual((cfg["coat"], cfg["size"], cfg["x"], cfg["y"], cfg["nap_after"]), ("calico", "Big", 100, 200, 60))
        self.assertEqual(cfg["schema"], 2)
        self.assertFalse(cfg["first_run"])               # an existing user gets no first-run balloon
        self.assertEqual(cfg["input_backend"], "poll")

    def test_null_y(self):                               # QA P2: TypeError in clamp_to_screen at start-up
        self.write_json({"x": 100, "y": None})
        cfg = config.load_cfg()
        self.assertEqual((cfg["x"], cfg["y"]), (None, None))

    def test_string_x(self):                             # QA P2 / UI U2: "100" crashed DeskCat()
        self.write_json({"x": "100", "y": 5})
        self.assertEqual((config.load_cfg()["x"], config.load_cfg()["y"]), (None, None))

    def test_position_variants(self):
        for x, y, want in ((100.0, -50.0, (100, -50)), (True, 5, (None, None)), (1.5, 2, (None, None)),
                           (10 ** 9, 5, (None, None)), ([1], 2, (None, None)), (0, 0, (0, 0))):
            self.write_json({"x": x, "y": y})
            cfg = config.load_cfg()
            self.assertEqual((cfg["x"], cfg["y"]), want, (x, y))

    def test_list_size(self):                            # QA P2: unhashable type: 'list'
        self.write_json({"size": ["Big"]})
        self.assertEqual(config.load_cfg()["size"], "Normal")

    def test_bad_and_case_insensitive_enums(self):
        self.write_json({"coat": "nope", "desk": 7, "size": "Huge"})   # bad coat = the 1 kHz retry loop (07 P1)
        cfg = config.load_cfg()
        self.assertEqual((cfg["coat"], cfg["desk"], cfg["size"]), ("pepper", "classic", "Normal"))
        self.write_json({"coat": "Calico", "desk": " MINT ", "size": "big"})
        cfg = config.load_cfg()
        self.assertEqual((cfg["coat"], cfg["desk"], cfg["size"]), ("calico", "mint", "Big"))

    def test_bools_strict(self):                         # QA: letters "yes" broke the BooleanVar
        self.write_json({"letters": "yes", "green": 1, "paused": None, "first_run": "no", "schema": 2})
        cfg = config.load_cfg()
        self.assertEqual((cfg["letters"], cfg["green"], cfg["paused"]), (True, False, False))
        self.assertFalse(cfg["first_run"])

    def test_nap_after(self):
        for v, want in (("45", 45), (5, 15), (0, 15), (-3, 15), (1000, 300), (60.4, 60), (True, 45),
                        (None, 45), (float("nan"), 45), (float("inf"), 45), (120, 120)):
            self.write_raw(json.dumps({"nap_after": v}).encode())          # json writes NaN/Infinity literals
            self.assertEqual(config.load_cfg()["nap_after"], want, v)

    def test_input_backend(self):
        for v, want in (("raw", "raw"), ("rawinput", "raw"), ("RawInput", "raw"), ("poll", "poll"),
                        ("Polling", "poll"), ("magic", "poll"), (1, "poll"), (None, "poll")):
            self.write_json({"input_backend": v})
            self.assertEqual(config.load_cfg()["input_backend"], want, v)

    def test_hidden_until(self):
        now = time.time()
        for v, want in ((now + 1800, now + 1800), (now - 5, None), (now + 99999, None), (-1, None),
                        ("soon", None), (None, None)):
            self.write_json({"hidden_until": v})
            self.assertEqual(config.load_cfg()["hidden_until"], want, v)  # -1 (indefinite) is never persisted

    def test_first_run(self):
        self.write_json({"schema": 2, "first_run": True})
        self.assertTrue(config.load_cfg()["first_run"])
        self.write_json({"schema": 2})
        self.assertFalse(config.load_cfg()["first_run"])
        self.write_json({"first_run": True})            # no schema = v1 file: existing user
        self.assertFalse(config.load_cfg()["first_run"])

    def test_schema(self):
        for v, want in ((None, 2), (1, 2), ("2", 2), (True, 2), (2, 2), (3, 3)):
            self.write_json({"schema": v})
            self.assertEqual(config.load_cfg()["schema"], want, v)

    def test_unknown_keys_preserved_on_load_and_save(self):
        self.write_json({"coat": "luna", "future": {"a": [1, 2]}, "hotkey": ""})
        cfg = config.load_cfg()
        self.assertEqual(cfg["future"], {"a": [1, 2]})
        self.assertTrue(config.save_cfg(cfg))
        with open(self.cfg_path, encoding="utf-8") as f:
            disk = json.load(f)
        self.assertEqual((disk["future"], disk["hotkey"], disk["coat"]), ({"a": [1, 2]}, "", "luna"))

    def test_utf8_bom(self):                              # QA P2: Notepad BOM reset everything
        self.write_raw(b"\xef\xbb\xbf" + json.dumps({"coat": "calico", "x": 10, "y": 20}).encode())
        cfg = config.load_cfg()
        self.assertEqual((cfg["coat"], cfg["x"], cfg["y"]), ("calico", 10, 20))
        self.assertEqual(self.files(), ["settings.json"])

    def test_utf16_bom(self):
        self.write_raw(json.dumps({"coat": "tortie"}).encode("utf-16"))
        self.assertEqual(config.load_cfg()["coat"], "tortie")

    def test_corrupt_files_are_moved_aside_not_overwritten(self):
        for data in (b'{"coat": "calico", "si', b"", b"[]", b"null", b'"text"', b"\xff\x00\x81garbage", b"[" * 5000):
            with self.subTest(data=data[:20]):
                self.setUp_clean()
                self.write_raw(data)
                cfg, problems, backup = config.load_cfg_detailed()
                self.assertValid(cfg)
                self.assertEqual(cfg["coat"], "pepper")
                self.assertFalse(cfg["first_run"])
                self.assertIsNotNone(backup)
                self.assertTrue(os.path.basename(backup).startswith("settings.json.bad-"))
                with open(backup, "rb") as f:
                    self.assertEqual(f.read(), data)            # byte-identical copy of the user's file
                self.assertFalse(os.path.exists(self.cfg_path))
                self.assertTrue(problems)
                self.assertTrue(config.save_cfg(cfg))           # the next save does not touch the backup
                with open(backup, "rb") as f:
                    self.assertEqual(f.read(), data)

    def setUp_clean(self):
        for f in self.files():
            os.remove(os.path.join(self.cfg_dir, f))

    def test_two_corrupt_loads_in_one_second_keep_both_backups(self):
        self.write_raw(b"{")
        b1 = config.load_cfg_detailed()[2]
        self.write_raw(b"{{")
        b2 = config.load_cfg_detailed()[2]
        self.assertNotEqual(b1, b2)
        self.assertEqual(len([f for f in self.files() if ".bad-" in f]), 2)

    def test_unreadable_file_gives_defaults_and_is_left_alone(self):
        self.write_json({"coat": "luna"})
        real_open = open

        def deny(path, *a, **kw):
            if os.path.abspath(path) == os.path.abspath(self.cfg_path):
                raise PermissionError(13, "denied")
            return real_open(path, *a, **kw)

        with mock.patch("builtins.open", deny):
            cfg, problems, backup = config.load_cfg_detailed()
        self.assertEqual(cfg["coat"], "pepper")
        self.assertFalse(cfg["first_run"])
        self.assertIsNone(backup)
        self.assertEqual(self.files(), ["settings.json"])

    def test_never_raises_on_hostile_values(self):
        hostile = [None, True, 0, -1, 1e308, float("nan"), "", "x" * 10000, [], [None], {}, {"a": {"b": []}}]
        keys = list(config.DEFAULTS)
        for i, v in enumerate(hostile):
            raw = {k: hostile[(i + j) % len(hostile)] for j, k in enumerate(keys)}
            self.write_raw(json.dumps(raw).encode())
            cfg = config.load_cfg()
            self.assertValid(cfg)

    def test_load_cfg_last_resort_guard(self):
        with mock.patch.object(config, "load_cfg_detailed", side_effect=RuntimeError("boom")):
            cfg = config.load_cfg()
        self.assertEqual(cfg["coat"], "pepper")


class Save(CfgCase):
    def test_atomic_save_roundtrip_and_no_temp_left(self):
        cfg = config.load_cfg()
        cfg.update(coat="mochi", x=12, y=34, nap_after=90)
        before = dict(cfg)
        self.assertIs(config.save_cfg(cfg), True)
        self.assertEqual(cfg, before)                                    # caller's dict untouched
        self.assertEqual(self.files(), ["settings.json"])
        again = config.load_cfg()
        self.assertEqual({k: again[k] for k in ("coat", "x", "y", "nap_after", "schema")},
                         {"coat": "mochi", "x": 12, "y": 34, "nap_after": 90, "schema": 2})
        self.assertTrue(again["first_run"])                              # persisted as given (no file before)

    def test_save_validates_what_it_writes(self):
        self.assertTrue(config.save_cfg({"coat": "nope", "x": "1", "y": 2, "nap_after": "a", "hidden_until": -1}))
        with open(self.cfg_path, encoding="utf-8") as f:
            disk = json.load(f)
        self.assertEqual((disk["coat"], disk["x"], disk["y"], disk["nap_after"], disk["hidden_until"]),
                         ("pepper", None, None, 45, None))

    def test_save_of_a_non_dict_never_raises(self):
        self.assertTrue(config.save_cfg(None))

    def test_unserialisable_unknown_value_returns_false_and_keeps_old_file(self):
        self.assertTrue(config.save_cfg({"coat": "luna"}))
        self.assertIs(config.save_cfg({"coat": "gold", "extra": object()}), False)
        self.assertEqual(config.load_cfg()["coat"], "luna")
        self.assertEqual(self.files(), ["settings.json"])

    def test_read_only_settings_file_returns_false(self):           # QA P4: Quit did nothing
        self.assertTrue(config.save_cfg({"coat": "luna"}))
        os.chmod(self.cfg_path, stat.S_IREAD)
        self.assertIs(config.save_cfg({"coat": "gold"}), False)
        os.chmod(self.cfg_path, stat.S_IWRITE | stat.S_IREAD)
        self.assertEqual(config.load_cfg()["coat"], "luna")
        self.assertEqual(self.files(), ["settings.json"])

    def test_unwritable_settings_dir_returns_false(self):
        os.makedirs(self.dir, exist_ok=True)
        with open(self.cfg_dir, "w") as f:                               # a file where the folder should be
            f.write("not a dir")
        self.assertIs(config.save_cfg({"coat": "gold"}), False)

    def test_temp_file_creation_failure_returns_false(self):
        with mock.patch.object(config.tempfile, "mkstemp", side_effect=PermissionError(13, "denied")):
            self.assertIs(config.save_cfg({"coat": "gold"}), False)

    def test_interrupted_write_keeps_old_file_and_cleans_temp(self):  # QA P3: truncated file on crash
        self.assertTrue(config.save_cfg({"coat": "luna"}))
        with mock.patch.object(config.os, "fsync", side_effect=OSError(28, "disk full")):
            self.assertIs(config.save_cfg({"coat": "gold"}), False)
        self.assertEqual(config.load_cfg()["coat"], "luna")
        self.assertEqual(self.files(), ["settings.json"])

    def test_replace_failure_keeps_old_file_and_cleans_temp(self):
        self.assertTrue(config.save_cfg({"coat": "luna"}))
        with mock.patch.object(config.os, "replace", side_effect=PermissionError(5, "AV lock")):
            self.assertIs(config.save_cfg({"coat": "gold"}), False)
        self.assertEqual(config.load_cfg()["coat"], "luna")
        self.assertEqual(self.files(), ["settings.json"])

    def test_written_file_is_plain_utf8_json(self):
        self.assertTrue(config.save_cfg(config.load_cfg()))
        with open(self.cfg_path, "rb") as f:
            data = f.read()
        self.assertFalse(data.startswith(b"\xef\xbb\xbf"))
        self.assertIsInstance(json.loads(data.decode("utf-8")), dict)


class Validate(unittest.TestCase):
    def test_validate_is_pure_and_reports_problems(self):
        raw = {"coat": "nope", "x": 1, "y": None, "nap_after": 5, "future": 1}
        snapshot = json.dumps(raw)
        cfg, problems = config.validate_cfg(raw, now=1000.0)
        self.assertEqual(json.dumps(raw), snapshot)
        self.assertEqual(cfg["future"], 1)
        joined = " ".join(problems)
        for word in ("coat", "x/y", "nap_after"):
            self.assertIn(word, joined)

    def test_hidden_forever_allowed_in_memory(self):
        cfg, _ = config.validate_cfg({"hidden_until": -1}, now=1000.0)
        self.assertEqual(cfg["hidden_until"], -1)
        self.assertIsNone(config.to_disk({"hidden_until": -1})["hidden_until"])

    def test_valid_input_has_no_problems(self):
        cfg, problems = config.validate_cfg(dict(config.DEFAULTS), now=1000.0)
        self.assertEqual(problems, [])
        self.assertEqual(cfg, config.DEFAULTS)


if __name__ == "__main__":
    unittest.main()
