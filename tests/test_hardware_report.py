import json
import unittest

from tools.check_stack import Refused
from tools.hardware_report import public_pair
from tools.evaluate import ROOT, coding_replay, codex_replay


def fixture(pause):
    return dict(schema=1, warmup_sha256="2"*64, matches_control=pause, steps=[2], node="14", graph_sha256="1"*64, cache_prompt=False,
                mode="interrupt" if pause else "sequential",
                hardware=dict(platform="Windows",gpu="NVIDIA GeForce RTX 4090",driver="621.47",total_mib=24564),
                preview=False, revision="f"*40, passed=True, same_instances=True,cleanup_complete=True,
                matches_warmup=True,round_trips=int(pause), reply_sha256=["2"*64], frame_sha256=["3"*64],
                total_ms=3200 if pause else 3400,render_ms=3200 if pause else 1300,private="never share this",
                requests=[dict(step=2,sent_ms=800,first_token_ms=1200 if pause else 2100,
                               completion_ms=1900 if pause else 2600,before_finish=pause)])


class TestPublicReport(unittest.TestCase):
    def test_public_fields_only(self):
        result=public_pair(fixture(False),fixture(True))
        self.assertEqual(result["interrupt"]["median_first_ms"],1200)
        for secret in ["never share this","3"*64,"2"*64]:
            self.assertNotIn(secret, json.dumps(result))

    def test_replay_recorded_three_interruptions(self):
        root = ROOT / "evidence/agent-4090"
        result = public_pair(*(json.loads((root / (mode + ".json")).read_bytes())
                               for mode in ("sequential", "interrupt")))
        self.assertEqual(result["verified_interruptions"], 3)
        self.assertEqual(result["sequential"]["total_ms"], 19422)
        self.assertEqual(result["interrupt"]["total_ms"], 40141)

    def test_reject_unrelated_or_failed(self):
        for change in [dict(preview=True),dict(same_instances=False),dict(render_ms=900),
                       dict(matches_control=False),dict(warmup_sha256="4"*64),dict(passed=False),
                       dict(frame_sha256=["4"*64]),dict(total_ms="private"),dict(round_trips=0)]:
            with self.assertRaises(Refused):
                public_pair(fixture(False),dict(fixture(True), **change))

    def test_recording_requires_the_original_video_and_a_real_reply(self):
        run = json.loads((ROOT / "evidence/agent-4090/codex-session.json").read_bytes())
        self.assertEqual(codex_replay(run)["checkin_ms"], 4969)
        for change in [dict(same_instances=False), dict(conditioning_sha256="1"*64),
                       dict(reply_step=6), dict(recording_sha256="2"*64),
                       dict(frame_rgb_sha256=run["frame_rgb_sha256"][:-1]),
                       dict(sampler=run["sampler"][:-1]+[["replaced", 20, 72000]])]:
            with self.assertRaises(ValueError):
                codex_replay(dict(run, **change))

    def test_both_arms_match_and_charge_queue_time(self):
        rows=json.loads((ROOT/"evidence/coding-4090.json").read_bytes())["runs"]
        stats=coding_replay(rows)
        self.assertEqual(stats["wan"]["defer"]["first_ms"],146406)
        self.assertEqual(stats["wan"]["interrupt"]["first_ms"],3735)
        for field in ["pixels_sha256","token_digest","manifest_sha256","cached"]:
            with self.assertRaises(ValueError):
                coding_replay([dict(rows[0], **{field:"changed"}),*rows[1:]])
