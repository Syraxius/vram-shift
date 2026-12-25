"""Release preparation and visibility checks. No external calls or live settings."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import prepare_kit as kit, stage_release as stage, public_settings as settings
from tools.alpha_check import policy_filename

SHA = "a"*40
PUBLIC = dict(full_name=kit.REPO, visibility="public", private=False, default_branch="main")
PRIVATE = dict(PUBLIC, visibility="private", private=True)


class Release(unittest.TestCase):
    def test_downloads_and_installers_agree_on_the_release(self):
        root = Path(__file__).resolve().parents[1]
        version = stage.TAG.removeprefix("v")
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run([sys.executable, str(root/"packaging/manifest.py"), folder, SHA], check=True)
            self.assertEqual(json.loads((Path(folder)/"manifest.json").read_bytes())["version"], version)
        for rel in ("desktop/package.json", "desktop/src-tauri/tauri.conf.json"):
            self.assertEqual(json.loads((root/rel).read_bytes())["version"], version)
        for rel in ("runtime/Cargo.toml", "desktop/src-tauri/Cargo.toml"):
            self.assertIn(f'version = "{version}"', (root/rel).read_text())
        readme = (root/"README.md").read_text()
        for asset in kit.INSTALLERS.values():
            self.assertIn(f"/releases/download/{stage.TAG}/{asset}", readme)
        self.assertIn(stage.TAG, (root/"skills/vramshift-setup/SKILL.md").read_text())

    def test_legacy_policy_or_current_but_never_both(self):
        for windows in (True, False):
            suffix = ".exe" if windows else ""
            files = {}
            for name in ("nvsb", "vramshift-policy"):
                key = "build/" + name + suffix
                self.assertEqual(policy_filename({key: "sha"}, windows), name + suffix)
                files[key] = "sha"
            for invalid in ({}, files):
                with self.assertRaises(ValueError):
                    policy_filename(invalid, windows)

    def test_published_release_needs_a_matching_tag_and_attestation_without_ci_retention(self):
        release = dict(tag_name=stage.TAG, draft=False)
        ref = dict(object=dict(type="commit", sha=SHA))
        with patch.object(kit, "gh", side_effect=[json.dumps(release),json.dumps(ref),b"",b""]) as gh, \
                patch.object(kit, "package", side_effect=lambda _,rev,info: info.update(manifest_sha256=rev)):
            _, _, result = kit.fetch(Path("new"), "linux", SHA, release=stage.TAG)
        self.assertTrue(result["github_attestation_verified"])
        self.assertIsNone(result["run"])
        self.assertEqual(gh.call_args_list[2].args[:3], ("release","download",stage.TAG))
        self.assertEqual(gh.call_args_list[3].args[:2], ("attestation","verify"))
        for bad in (dict(release,draft=True),dict(release,tag_name="other"),release):
            with patch.object(kit, "gh", side_effect=[json.dumps(bad),json.dumps(ref)]), self.assertRaises(ValueError):
                kit.check_release(stage.TAG,"b"*40)
        with patch.object(kit,"gh") as gh:
            with self.assertRaises(ValueError):
                kit.fetch(Path("."),"linux",SHA,release=stage.TAG,unattested_private=True)
            with self.assertRaises(ValueError):
                kit.check_release("--latest", SHA)
            gh.assert_not_called()

    def test_incomplete_stage_or_rehearsal_cannot_create_a_draft(self):
        with tempfile.TemporaryDirectory() as td, patch.object(stage, "create_draft") as upload, \
                patch.object(kit, "trusted_run", return_value=10), \
                patch.object(kit, "fetch", side_effect=ValueError("missing")):
            dst = Path(td)/"new"
            with self.assertRaises(ValueError):
                stage.stage(dst,SHA,draft=True,unattested_private=True)
            with self.assertRaises(ValueError):
                stage.stage(dst,SHA,draft=True)
            upload.assert_not_called()
            self.assertFalse(dst.exists())

    def test_draft_only_and_exact_remote_digests(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            digest=hashlib.sha256(b"demo").hexdigest()
            builds={n:dict(revision=SHA,sha256=digest,github_attestation_verified=True)
                    for n in [*kit.NAMES.values(), *kit.INSTALLERS.values()]}
            with self.assertRaises(ValueError):
                stage.create_draft(root, SHA, {n: builds[n] for n in kit.NAMES.values()})
            assets=[]
            for name in builds:
                for suffix in ("",".sha256"):
                    (root/(name+suffix)).write_bytes(b"demo")
                    assets.append(dict(name=name+suffix, digest="sha256:"+digest))
            remote=dict(isDraft=True, isPrerelease=True, targetCommitish=SHA, assets=assets, url="draft")
            for bad in ({},dict(isDraft=False),dict(assets=assets[:-1]),dict(targetCommitish="other")):
                with patch.object(kit,"gh",side_effect=[json.dumps(PUBLIC),"[]",b"",json.dumps(dict(remote,**bad))]) as gh:
                    if bad:
                        with self.assertRaises(ValueError):
                            stage.create_draft(root,SHA,builds)
                    else:
                        self.assertEqual(stage.create_draft(root,SHA,builds),"draft")
                    command=gh.call_args_list[2].args
                    self.assertIn("--draft",command)
                    self.assertIn("--prerelease",command)
                    self.assertIn("--latest=false",command)
                    self.assertEqual(command[command.index("--target")+1],SHA)
            with patch.object(kit, "gh", return_value=json.dumps(PRIVATE)) as gh, self.assertRaises(ValueError):
                stage.create_draft(root,SHA,builds)
            self.assertEqual(gh.call_count,1)

    def test_settings_do_not_change_private_repo_and_preserve_existing_rules(self):
        with patch.object(kit,"gh",return_value=json.dumps(PRIVATE)) as gh:
            self.assertIn("pending", settings.check())
            with self.assertRaises(ValueError):
                settings.check(True)
            self.assertEqual([call.args[0] for call in gh.call_args_list],["api","api"])
            self.assertTrue(all(len(call.args)==2 for call in gh.call_args_list))
        rule=json.loads(settings.RULESET.read_bytes())
        params=rule["rules"][-1]["parameters"]
        self.assertIs(params["do_not_enforce_on_create"], False)
        self.assertIs(params["strict_required_status_checks_policy"], True)
        checks=params["required_status_checks"]
        self.assertEqual({r["context"] for r in checks},{"verify","tray","windows-package","windows-native"})
        existing=[[dict(id=1,name=rule["name"])]]
        relaxed=json.loads(settings.RULESET.read_bytes())
        relaxed["rules"][-1]["parameters"]["do_not_enforce_on_create"]=True
        items=[PUBLIC,dict(enabled=True),existing,relaxed]
        with patch.object(kit,"gh",side_effect=list(map(json.dumps,items))) as gh:
            self.assertEqual(settings.check(True)["branch_protection"],"review existing ruleset")
            self.assertFalse(any("--method" in c.args for c in gh.call_args_list))
        items=[PUBLIC,dict(enabled=True),existing,dict(rule,enforcement="disabled")]
        with patch.object(kit,"gh",side_effect=list(map(json.dumps,items))) as gh:
            self.assertEqual(settings.check(True)["branch_protection"],"review existing ruleset")
            self.assertFalse(any("--method" in c.args for c in gh.call_args_list))
        items=[PUBLIC,dict(enabled=False),[],None,None,PUBLIC,dict(enabled=True),existing,rule]
        with patch.object(kit,"gh",side_effect=list(map(json.dumps,items))) as gh:
            self.assertEqual(settings.check(True)["branch_protection"],"matches")
            self.assertEqual([c.args[2] for c in gh.call_args_list if "--method" in c.args],["PUT","POST"])
