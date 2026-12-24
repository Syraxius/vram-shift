"""Keep links, machine-readable discovery and the actual CLI in sync."""
import json
from pathlib import Path
import re
import subprocess
import unittest
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]


class Documentation(unittest.TestCase):
    def test_local_links_and_sections(self):
        sources = list(ROOT.glob("*.md"))
        for name in (".github", "docs", "evidence", "packaging", "skills", "tray"):
            sources.extend((ROOT / name).rglob("*.md"))
        links = re.compile(r'\]\(([^\s)]+)\)|<(?:a|img)\s[^>]*?(?:href|src)="([^"]+)"')
        for source in sources:
            for md, html in links.findall(source.read_text(encoding="utf-8")):
                href = urlsplit(md or html)
                if href.scheme or href.netloc:
                    continue
                dest = (source.parent / unquote(href.path)).resolve() if href.path else source
                with self.subTest(page=str(source.relative_to(ROOT)), link=md or html):
                    self.assertTrue(dest.is_relative_to(ROOT) and dest.exists())
                    if href.fragment and dest.suffix == ".md":
                        headings = re.findall(r"^#{1,6} (.+)$", dest.read_text(encoding="utf-8"), re.M)
                        anchors = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}
                        self.assertIn(unquote(href.fragment), anchors)

    def test_normal_workflows_use_automatic_sharing(self):
        skills = ROOT / "skills"
        for name in ("discover", "operate", "workflow"):
            with self.subTest(skill=name):
                instructions = (skills / f"vramshift-{name}" / "SKILL.md").read_text(encoding="utf-8")
                self.assertIn("auto status", instructions)
                self.assertIn("PID", instructions)
                self.assertIn("turns", instructions)
        workflow = (skills / "vramshift-workflow" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("vramshift-add-app", workflow)
        self.assertIn("prompt ID", workflow)
        self.assertIn("windows-comfyui", workflow)

    def test_agent_discovery(self):
        setup = json.loads((ROOT / "compatibility.json").read_bytes())["agent_setup"]
        cli = setup["cli"]
        auto = setup["automatic"]
        for name in ("guide", "scoped_check", "catalog_only_test"):
            self.assertTrue((ROOT / auto[name]).is_file(), auto[name])
        self.assertFalse(auto["catalog_required"])
        instructions = (ROOT / auto["guide"]).read_text(encoding="utf-8")
        for action in ("setup", "status", "disable"):
            self.assertEqual(auto[action], ["auto", action])
            self.assertIn(" ".join(auto[action]), instructions)
        for path in (setup["instructions"], setup["package_helper"], setup["prepare"], setup["local_workflow"],
                     cli["reference"], setup["discovery"], *setup["skills"]):
            self.assertTrue((ROOT / path).is_file(), path)
        help_text = subprocess.check_output(
            ["cargo", "run", "--quiet", "--locked", "--manifest-path", str(ROOT / setup["package_helper"]),
             "--", "--help"], text=True)
        self.assertEqual(set(cli["commands"]), set(re.findall(r"^  ([a-z-]+)", help_text, re.M)))
        guide = (ROOT / cli["reference"]).read_text(encoding="utf-8")
        for cmd in cli["commands"]:
            self.assertRegex(guide, rf"\| `{re.escape(cmd)}[ `]")
        for key in ("windows", "linux", "catalog_guard", "stop_guard"):
            self.assertIn(cli[key], guide)
