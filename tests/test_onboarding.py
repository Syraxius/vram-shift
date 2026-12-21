"""Local-only onboarding fixtures. No GPU, network or app launches."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("discover", ROOT/"skills/vramshift-discover/scripts/discover.py")
discover = importlib.util.module_from_spec(spec)
spec.loader.exec_module(discover)


class Discovery(unittest.TestCase):
    def test_restricted_roots_dedup_and_no_execution(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            program = root/("llama-server.exe" if os.name == "nt" else "llama-server")
            program.write_text("#!/bin/sh\nexit 99\n")
            program.chmod(0o755)
            (root/"Comfy UI"/"comfy").mkdir(parents=True)
            (root/"Comfy UI"/"main.py").write_text("raise AssertionError()")
            (root/"main.py").touch()
            (root/"models").mkdir()
            (root/"models"/"local_basalt.py").touch()
            (root/"local_basalt.py").touch()
            with patch("subprocess.Popen", side_effect=AssertionError):
                result = discover.scan([root, root], path=str(root))
            self.assertEqual([r["adapter_hint"] for r in result["candidates"]], ["basalt", "comfy", "llama"])
            self.assertFalse(result["partial"])
            self.assertEqual(discover.scan([root/"models"/"absent"])["candidates"], [])
            with patch.object(discover, "MAX_DIRS", 1):
                self.assertTrue(discover.scan([root])["partial"])

    @unittest.skipIf(os.name == "nt", "Windows symlinks can require extra privileges")
    def test_no_directory_symlinks_or_unsupported_integration_claims(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root/"apps").mkdir()
            (root/"llama-server").touch()
            (root/"apps"/"outside").symlink_to(root, target_is_directory=True)
            (root/"apps"/"local_basalt.py").symlink_to(root/"llama-server")
            (root/"apps"/"vllm").symlink_to(root/"llama-server")
            (root/"apps"/"ollama").touch()
            result = discover.scan([root/"apps"], path=str(root/"apps"))
            self.assertEqual(len(result["candidates"]), 1)
            self.assertIsNone(result["candidates"][0]["adapter_hint"])
