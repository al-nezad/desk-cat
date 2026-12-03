"""privacy: label whitelist, redaction, password check smoke test (reads the current focus only)."""
import unittest

try:
    import tests.test_input_helpers  # noqa: F401  (APPDATA, sys.path)
except ImportError:
    import test_input_helpers  # noqa: F401

from deskcat import privacy


class PrivacyTests(unittest.TestCase):
    def test_whitelist(self):
        allowed = {vk for vk in range(0x100) if privacy.label_for(vk) is not None}
        self.assertEqual(allowed, set(range(0x30, 0x3A)) | set(range(0x41, 0x5B)) | set(range(0x60, 0x6A)))
        self.assertEqual(privacy.label_for(0x41), "A")
        self.assertEqual(privacy.label_for(0x65), "5")
        self.assertTrue(all(len(privacy.label_for(v)) == 1 for v in allowed))

    def test_redact(self):
        self.assertEqual(privacy.redact("A", True, False), "A")
        self.assertIsNone(privacy.redact("A", False, False))
        self.assertIsNone(privacy.redact("A", True, True))

    def test_password_focused_returns_bool(self):
        self.assertIn(privacy.password_focused(), (True, False))


if __name__ == "__main__":
    unittest.main()
