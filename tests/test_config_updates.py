"""Settings keys for in-app updates: update_check, update_last_check, update_notified, update_skipped."""
import json
import time
import unittest

from tests.test_config import CfgCase, config


class UpdateKeys(CfgCase):
    def load(self, **raw):
        self.write_json(dict(raw, schema=2))
        return config.load_cfg()

    def test_defaults(self):
        cfg = config.load_cfg()
        self.assertEqual((cfg["update_check"], cfg["update_last_check"], cfg["update_notified"],
                          cfg["update_skipped"]), (True, None, "", ""))
        self.assertEqual(config.validate_cfg(dict(config.DEFAULTS), now=1000.0)[1], [])

    def test_v1_file_gets_defaults(self):
        self.write_json({"coat": "luna"})
        cfg = config.load_cfg()
        self.assertEqual((cfg["update_check"], cfg["update_last_check"], cfg["update_notified"],
                          cfg["update_skipped"]), (True, None, "", ""))

    def test_update_check_strict_bool(self):
        for v, want in ((False, False), (True, True), ("no", True), (0, True), (None, True)):
            self.assertIs(self.load(update_check=v)["update_check"], want, v)

    def test_last_check(self):
        now = time.time()
        for v, want in ((now - 3600, now - 3600), (now + 3600, now + 3600), (0, 0.0), (1700000000, 1.7e9),
                        (now + 86400 + 120, None), (-5, None), ("yesterday", None), (True, None), (None, None),
                        (float("nan"), None), ([now], None)):
            self.write_raw(json.dumps({"schema": 2, "update_last_check": v}).encode())
            got = config.load_cfg()["update_last_check"]
            self.assertEqual(got, want, v)
            self.assertTrue(got is None or type(got) is float)

    def test_versions(self):
        for v, want in (("1.1.3", "1.1.3"), ("v1.2.0", "v1.2.0"), (" 1.2.0 ", "1.2.0"), ("1.2.0-rc1", "1.2.0-rc1"),
                        ("", ""), ("1", ""), ("latest", ""), ("1.2.3.4.5", ""), (113, ""), (None, ""),
                        ("1.2.3; rm -rf", ""), ("x" * 100, "")):
            for key in ("update_notified", "update_skipped"):
                self.assertEqual(self.load(**{key: v})[key], want, (key, v))

    def test_problems_reported(self):
        _, problems = config.validate_cfg({"update_check": "yes", "update_last_check": 1e12,
                                           "update_notified": 5, "update_skipped": "nope"}, now=1000.0)
        joined = " ".join(problems)
        for key in ("update_check", "update_last_check", "update_notified", "update_skipped"):
            self.assertIn(key, joined)

    def test_roundtrip(self):
        cfg = config.load_cfg()
        now = time.time()
        cfg.update(update_check=False, update_last_check=now, update_notified="1.1.4", update_skipped="v1.1.5")
        self.assertTrue(config.save_cfg(cfg))
        again = config.load_cfg()
        self.assertEqual((again["update_check"], again["update_last_check"], again["update_notified"],
                          again["update_skipped"]), (False, now, "1.1.4", "v1.1.5"))


if __name__ == "__main__":
    unittest.main()
