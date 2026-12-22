"""Local-only onboarding fixtures. No GPU, network or app launches."""
import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import prepare_kit as kit, stage_release

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("discover", ROOT/"skills/vramshift-discover/scripts/discover.py")
discover = importlib.util.module_from_spec(spec)
spec.loader.exec_module(discover)
SHA = "a" * 40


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


class Installer(unittest.TestCase):
    def test_release_preview_includes_both_installers_but_does_not_publish(self):
        def gh(*args):
            if args[0] == "attestation":
                self.assertIn("refs/heads/release/alpha-1", args)
                return b""
            self.assertEqual(args[:3], ("run", "download", "17"))
            system, mode = args[args.index("-n") + 1].split("-")
            file = (kit.INSTALLERS if mode == "installer" else kit.NAMES)[system]
            folder = Path(args[-1])
            (folder / file).write_bytes(b"kit")
            digest = hashlib.sha256(b"kit").hexdigest()
            (folder / (file + ".sha256")).write_text(digest + "  " + file)

        def package(archive, revision, info):
            info["manifest_sha256"] = revision
            return hashlib.sha256(archive.read_bytes()).hexdigest()

        with tempfile.TemporaryDirectory() as td, patch.object(kit, "gh", side_effect=gh), \
                patch.object(kit, "trusted_run", return_value=17), patch.object(kit, "package", side_effect=package):
            folder = Path(td) / "review"
            self.assertFalse(stage_release.stage(folder, SHA)["published"])
            html = (folder/"index.html").read_text(encoding="utf-8")
            notes = (folder/"notes.md").read_text(encoding="utf-8")
            for name in kit.INSTALLERS.values():
                self.assertIn('href="' + name + '"', html)
                self.assertIn("/releases/download/" + stage_release.TAG + "/" + name, notes)
                self.assertTrue((folder / name).is_file())
                self.assertTrue((folder / (name+".sha256")).is_file())

    def test_only_verified_installer_published_to_destination(self):
        for system, name in kit.INSTALLERS.items():
            for bad in ("digest", "attestation", None):
                with self.subTest(system=system, bad=bad), tempfile.TemporaryDirectory() as td:
                    dst = Path(td)/"new"
                    def gh(*args):
                        if args[0] == "attestation":
                            self.assertIn(SHA, args)
                            self.assertIn("refs/heads/main", args)
                            if bad == "attestation":
                                raise kit.subprocess.CalledProcessError(1, "gh")
                        else:
                            self.assertEqual(args[:3], ("run", "download", "17"))
                            self.assertIn(system+"-installer", args)
                            folder = Path(args[-1])
                            (folder/name).write_bytes(b"modified" if bad=="digest" else b"package")
                            (folder/"unexpected").touch()
                            checksum = hashlib.sha256(b"package").hexdigest()
                            (folder/(name+".sha256")).write_text(checksum+"  "+name)
                    with patch.object(kit, "trusted_run", return_value=17), patch.object(kit, "gh", side_effect=gh):
                        if bad:
                            with self.assertRaises(ValueError):
                                kit.prepare(dst, SHA, system, main=True, installer=True)
                            self.assertFalse(dst.exists())
                        else:
                            data = kit.prepare(dst, SHA, system, main=True, installer=True)
                            self.assertFalse(data["launched"])
                            self.assertTrue(data["github_attestation_verified"])
                            self.assertEqual(set(p.name for p in dst.iterdir()), {name, name+".sha256"})
                            with self.assertRaises(ValueError):
                                kit.prepare(dst, SHA, system, main=True, installer=True)

    def test_no_unattested_installer(self):
        with patch.object(kit, "gh") as gh, self.assertRaises(ValueError):
            kit.prepare(Path("new"), SHA, "windows", unattested_private=True, installer=True)
        gh.assert_not_called()
