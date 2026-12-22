import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools.alpha_check import package, windows_result, check_matrix_inputs
from tools.evaluate import verify_short_wan
from tools import prepare_kit

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence/alpha-9486f4e"


class Candidate(unittest.TestCase):
    def test_setup_and_workflow_target_the_same_repository(self):
        url = "https://github.com/" + prepare_kit.REPO
        self.assertEqual(json.loads((ROOT / "compatibility.json").read_bytes())["repository"], url)
        workflow = (ROOT / prepare_kit.WORKFLOW).read_text(encoding="utf-8")
        self.assertIn(f"github.repository == '{prepare_kit.REPO}'", workflow)
        for guide in ("README.md", "skills/vramshift-setup/SKILL.md", "CITATION.cff"):
            self.assertIn(url, (ROOT / guide).read_text(encoding="utf-8"))

    def test_packaged_reports_and_rejected_changes(self):
        kit = dict(manifest_sha256=json.loads((EVIDENCE / "windows-gpu.json").read_bytes())["result"]["manifest_sha256"],
                   files={"build/nvsb-apps.dll":json.loads((EVIDENCE / "windows-basalt-qwen.json").read_bytes())["dll_sha256"]})
        for name in ("image", "video", "glimmer", "basalt-qwen", "basalt-deepseek"):
            data = json.loads((EVIDENCE / f"windows-{name}.json").read_bytes())
            windows_result(name, data, kit)
            with self.assertRaises(ValueError):
                windows_result(name, dict(data, manifest_sha256="other"), kit)
            if name.startswith("basalt-"):
                data["second"] = "different answer"
            else:
                data["events"][2]["prompt_id"] = "other render"
            with self.assertRaises(ValueError):
                windows_result(name, data, kit)

    def test_rust_reports_require_live_restores_and_exact_job_events(self):
        data = json.loads((EVIDENCE / "windows-basalt-qwen.json").read_bytes())
        kit = dict(controller="rust-v1", manifest_sha256=data["manifest_sha256"],
                   files={"build/nvsb-apps.dll":data["dll_sha256"]})
        with self.assertRaises((KeyError, ValueError)):
            windows_result("basalt-qwen", data, kit)
        data.update(controller="rust-v1", same_instances=True, restored_rows=["model","tensor"],
                    restored_mib=[3283,8], bytes_verified=3291 << 20)
        windows_result("basalt-qwen", data, kit)
        for bad in (dict(same_instances=False),dict(restored_rows=["tensor","model"]),dict(bytes_verified=1)):
            with self.assertRaises(ValueError):
                windows_result("basalt-qwen",dict(data,**bad),kit)
        image = json.loads((EVIDENCE / "windows-image.json").read_bytes())
        with self.assertRaises(ValueError):
            windows_result("image", image, kit)
        windows_result("image", dict(image, watch=["timeout","completed"]), kit)

    def test_matrix_requires_identical_runtime_and_options(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            kit = dict(manifest_sha256="a",files={"experiment/kit.py":"b","build/vramshift-policy.exe":"c",
                                                   "build/nvsb-apps.dll":"d"})
            plan = dict(candidate=dict(revision="test", manifest_sha256="a"), wan_reserve=8.5,
                        pins=0, save=True, partial=False, code={"kit.py":"b"})
            (path/"plan.json").write_text(json.dumps(plan))
            for group in ("wan-16384", "wan-131072", "qwen-16384", "qwen-131072"):
                (path/group).mkdir()
                (path/group/"inputs.json").write_text(json.dumps(dict(solo_hold_mib=0,
                    sha256={"vramshift-policy.exe":"c", "nvsb-apps.dll":"d"})))
            check_matrix_inputs(path, kit, "test")
            for field in kit["files"]:
                with self.subTest(field=field), self.assertRaises(ValueError):
                    check_matrix_inputs(path, dict(kit,files={**kit["files"],field:"changed"}), "test")
            with self.assertRaises(ValueError):
                check_matrix_inputs(path, kit, "other")

    def test_reserve_replay_cannot_replace_original_failure(self):
        data = json.loads((ROOT / "evidence/windows-wan-16k-replay.json").read_bytes())
        self.assertFalse(verify_short_wan(data)["original_comparison_passed"])
        data["original_rgba"]["solo"] = data["replays"][-1]["pixels_sha256"]
        with self.assertRaises(ValueError):
            verify_short_wan(data)


class Inventory(unittest.TestCase):
    def test_only_successful_upstream_pushes(self):
        sha = "a"*40
        listing = json.dumps([dict(headSha=sha, databaseId=10)])
        run = dict(id=10, head_sha=sha, head_repository=dict(full_name=prepare_kit.REPO),
                   head_branch=prepare_kit.BRANCH, event="push", path=prepare_kit.WORKFLOW, conclusion="success")
        with patch.object(prepare_kit, "gh", side_effect=[listing,json.dumps(run)]):
            self.assertEqual(prepare_kit.trusted_run(sha),10)
        for bad in (dict(head_repository=dict(full_name="fork/example")), dict(head_sha="b"*40),
                    dict(event="pull_request"), dict(path="some-other-job"), dict(conclusion="failure")):
            with self.subTest(bad=bad), patch.object(prepare_kit,"gh",side_effect=[listing,json.dumps(dict(run,**bad))]):
                with self.assertRaises(ValueError):
                    prepare_kit.trusted_run(sha)

    def test_main_kit_is_explicit_and_cannot_use_release_or_private_provenance(self):
        sha = "b"*40
        listing = json.dumps([dict(headSha=sha, databaseId=17)])
        run = dict(id=17, head_sha=sha, head_repository=dict(full_name=prepare_kit.REPO),
                   head_branch="main", event="push", path=prepare_kit.WORKFLOW, conclusion="success")
        with patch.object(prepare_kit, "gh", side_effect=[listing, json.dumps(run), b""]) as gh:
            self.assertEqual(prepare_kit.trusted_run(sha, main=True), 17)
            self.assertIn("main", gh.call_args_list[0].args)
            self.assertTrue(prepare_kit.verify_provenance(Path("kit"), sha, main=True))
            self.assertIn("refs/heads/main", gh.call_args.args)
            self.assertIn(sha, gh.call_args.args)
        for branch, main in (("main", False), (prepare_kit.BRANCH, True)):
            with patch.object(prepare_kit, "gh", side_effect=[listing, json.dumps(dict(run, head_branch=branch))]):
                with self.assertRaises(ValueError):
                    prepare_kit.trusted_run(sha, main=main)
        with patch.object(prepare_kit, "gh") as gh:
            with self.assertRaises(ValueError):
                prepare_kit.verify_provenance(Path("kit"), sha, True, main=True)
            with self.assertRaises(ValueError):
                prepare_kit.prepare(Path("kit"), sha, "linux", release="v1.0.0", main=True)
            gh.assert_not_called()

    def test_existing_target_never_downloads(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(prepare_kit,"gh") as gh:
            with self.assertRaises(ValueError):
                prepare_kit.prepare(Path(folder), "a"*40, "linux")
            gh.assert_not_called()

    def test_verify_binds_archive_source_and_builder(self):
        sha = "a"*40
        for name in prepare_kit.NAMES.values():
            archive = Path("downloads") / name
            with self.subTest(name=name), patch.object(prepare_kit, "gh") as gh:
                self.assertTrue(prepare_kit.verify_provenance(archive, sha))
                gh.assert_called_once_with(
                    "attestation", "verify", str(archive), "--repo", "Syraxius/vramshift-unified-memory",
                    "--signer-workflow", "Syraxius/vramshift-unified-memory/.github/workflows/check.yml",
                    "--source-ref", "refs/heads/release/alpha-1", "--source-digest", sha,
                    "--predicate-type", "https://slsa.dev/provenance/v1", "--deny-self-hosted-runners")

    def test_attestation_failure_prevents_parsing_or_extracting(self):
        for failure in (subprocess.CalledProcessError(1, "gh"), subprocess.TimeoutExpired("gh", 1)):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as folder, \
                    patch.object(prepare_kit.platform, "machine", return_value="x86_64"), \
                    patch.object(prepare_kit, "trusted_run", return_value=10), \
                    patch.object(prepare_kit, "package") as inventory, \
                    patch.object(prepare_kit, "gh", side_effect=[b"", failure]) as gh:
                with self.assertRaisesRegex(ValueError, "attestation verification failed"):
                    prepare_kit.prepare(Path(folder) / "new", "a"*40, "linux")
                self.assertEqual(gh.call_count, 2)
                inventory.assert_not_called()
                self.assertEqual(list(Path(folder).iterdir()), [])

    def test_private_preview_exception_requires_live_upstream_visibility(self):
        repo = dict(full_name=prepare_kit.REPO, private=True, visibility="private")
        with patch.object(prepare_kit, "gh", return_value=json.dumps(repo)) as gh:
            self.assertFalse(prepare_kit.verify_provenance(Path("kit"), "a"*40, True))
            gh.assert_called_once_with("api", "repos/Syraxius/vramshift-unified-memory")
        for other in ({}, dict(repo, private=False), dict(repo, visibility="public"),
                      dict(repo, full_name="fork/VRAMShift"), dict(repo, private="false")):
            with self.subTest(repo=other), patch.object(prepare_kit, "gh", return_value=json.dumps(other)):
                with self.assertRaisesRegex(ValueError, "confirmed private upstream"):
                    prepare_kit.verify_provenance(Path("kit"), "a"*40, True)

    def test_archive_and_inner_manifest_are_independent_checks(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"kit.zip"
            def make(extra="", content=b"ok", native=False, omit=None, included=None):
                names = ("VRAMShift.exe", "build/nvsb-apps.dll", "build/vramshift-policy.exe",
                         "experiment/catalog.py", "experiment/launcher.py", "experiment/controller.py",
                         "experiment/kit.py", "experiment/agent.py", "notices/runtime.md")
                if native:
                    names = names[:3] + ("vramshiftctl.exe", "experiment/basalt_host.py",
                                         "HardwareCheck.exe", "StabilityCheck.exe", "notices/runtime.md")
                payload = {name:b"ok" for name in names if name != omit}
                if included:
                    payload[included] = b"unexpected"
                for key in ("LICENSE", "NOTICE"):
                    payload[key] = (Path(__file__).resolve().parents[1]/key).read_bytes()
                ref = hashlib.sha256(b"text").hexdigest()
                payload["notices/desktop.json"] = json.dumps(dict(
                    dependencies=[dict(texts=[ref])], notices={ref:"text"})).encode()
                files = {name:hashlib.sha256(data).hexdigest() for name,data in payload.items()}
                with zipfile.ZipFile(path, "w") as archive:
                    for name,data in payload.items():
                        archive.writestr(name, content if name == names[0] else data)
                    archive.writestr("Setup.exe", b"stub")
                    manifest = dict(schema=1, revision="abc", files=files)
                    if native:
                        manifest["controller"] = "rust-v1"
                    archive.writestr("manifest.json", json.dumps(manifest))
                    if extra:
                        archive.writestr(extra, b"test")
                Path(str(path)+".sha256").write_text(hashlib.sha256(path.read_bytes()).hexdigest()+"  kit.zip")
            make()
            self.assertEqual(len(package(path,"abc")),64)
            with self.assertRaises(ValueError):
                package(path,"xyz")
            for name in ("apps.xml", "../payload", "another.dll"):
                make(extra=name)
                with self.assertRaises(ValueError):
                    package(path, "abc")
            make(content=b"tamper")
            with self.assertRaises(ValueError):
                package(path,"abc")
            make(native=True)
            self.assertEqual(len(package(path,"abc")),64)
            for case in (dict(omit="vramshiftctl.exe"), dict(omit="experiment/basalt_host.py"),
                         dict(included="python/python.exe"), dict(included="experiment/agent.py")):
                make(native=True, **case)
                with self.subTest(case=case), self.assertRaises(ValueError):
                    package(path, "abc")
