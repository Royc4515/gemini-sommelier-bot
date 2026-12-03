"""Tests for the Apps Script reply check (spec 011 AC 7, 8)."""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from apps_script_client import AppsScriptError, check_reply  # noqa: E402


class CheckReplyTests(unittest.TestCase):
    def test_an_expected_status_passes_the_reply_through(self):
        reply = {"status": "success", "first_row": 42}
        self.assertIs(check_reply(reply, ("success",), "memory save"), reply)
        self.assertEqual(check_reply({"status": "cleared"}, ("success", "cleared"),
                                     "state clear"), {"status": "cleared"})

    def test_an_error_reply_raises_with_the_scripts_own_text(self):
        # Apps Script reports failures as HTTP 200 with {"error": ...}.
        with self.assertRaises(AppsScriptError) as ctx:
            check_reply({"error": "Exception: Your input contains more than the "
                                  "maximum of 50000 characters in a single cell."},
                        ("success",), "memory save")
        self.assertIn("memory save", str(ctx.exception))
        self.assertIn("50000 characters", str(ctx.exception))

    def test_a_missing_or_unexpected_status_raises(self):
        for reply in ({}, {"status": "cleared"}, None, ["success"]):
            with self.subTest(reply=reply), self.assertRaises(AppsScriptError):
                check_reply(reply, ("success",), "state set")

    def test_the_error_text_is_redacted_and_capped(self):
        with patch.dict(os.environ, {"SHEETS_SECRET": "s3cret-value"}):
            with self.assertRaises(AppsScriptError) as ctx:
                check_reply({"error": "bad key s3cret-value " + "x" * 500},
                            ("success",), "memory save")
        text = str(ctx.exception)
        self.assertNotIn("s3cret-value", text)
        self.assertLess(len(text), 260)


if __name__ == "__main__":
    unittest.main()
