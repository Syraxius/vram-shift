"""Privacy scanner regression cases contain only synthetic tokens and paths."""
import re
import unittest
from tools.history_audit import PATTERNS, SENSITIVE


class DisclosureTests(unittest.TestCase):
    def test_markers(self):
        for name, value in {
            "workspace path": b"work" + b"space/example-app",
            "embedded user profile": b"%USERPROFILE%" + b"/Documents/example",
            "private IPv4": b"192." + b"168.0.1",
            "credential": b"github_pat_" + b"q"*50,
        }.items():
            self.assertTrue(re.search(PATTERNS[name], value), name)

    def test_receipts_and_settings_are_private(self):
        for name in ["gpu-check.json", "app/apps.v1.json", "runtime.json", "examples/.env.dev"]:
            self.assertTrue(SENSITIVE.search(name))
        self.assertFalse(SENSITIVE.search("evidence/windows-gpu.json"))
