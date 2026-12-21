import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from experiment.batch_trace import Watch, instrument, probe_mode
from tools.evaluate import verify_wan_replay


# Same anchors as the pinned, single-device ComfyUI sampler. No GPU required.
SAMPLER = """
def _calc_cond_batch(model, x_in, timestep=None, model_options=None):
    model.current_patcher.prepare_state(timestep, model_options)
    for group in [None]:
        for remaining in [2]:
            free_memory = model.free
            to_batch = [0]
            cond_shapes = {}
            for i in (1, 2):
                input_shape = 2 // i
                if model.memory_required(input_shape, cond_shapes=cond_shapes) * 1.5 < free_memory:
                    to_batch = list(range(input_shape))
                    break
            input_x = []
            return to_batch

def _calc_cond_batch_multigpu():
    return 'untouched'
"""


class BatchTraceTests(unittest.TestCase):
    def test_modes(self):
        self.assertEqual([probe_mode(v) for v in ("0", "1")], [0, 1])
        for value in ("split:3,6,15", "pressure:1024:1,20"):
            self.assertEqual(probe_mode(value), value)
        for value in ("", "2", "split:", "split:0", "split:21", "pressure:0:3",
                      "pressure:1025:3", "pressure:512:1,", "pressure:-4:7"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                probe_mode(value)

    def test_fail_closed_when_sampler_changes(self):
        with self.assertRaisesRegex(RuntimeError, "Sampler changed"):
            instrument(SAMPLER.replace("1.5", "1.6"))

    def run_steps(self, mode):
        with tempfile.TemporaryDirectory() as folder, patch.dict(sys.modules, torch=MagicMock()) as fake:
            out = Path(folder) / "trace"
            probe = Watch(out, probe_mode(mode))
            env = dict(_nvsb_sample=probe.sample, _nvsb_next=probe.begin)
            exec(instrument(SAMPLER), env)
            x = MagicMock()
            x.detach().contiguous().view().cpu().numpy().tobytes.return_value = b"latent"
            model = SimpleNamespace(current_patcher=MagicMock(),
                                    memory_required=lambda size, **_: size * 10)
            for free in (31, 31, 30):
                model.free = free
                batch = env["_calc_cond_batch"](model, x)
                self.assertIsNone(probe.hold)
                self.assertEqual(len(batch), json.loads(out.read_bytes().splitlines()[-1])["chunks"])
            rows = list(map(json.loads, out.read_bytes().splitlines()))
            self.assertEqual([r["step"] for r in rows], [1, 2, 3])
            self.assertEqual([r["natural"] for r in rows], [2, 2, 1])
            self.assertEqual([r["threshold"] for r in rows], [30, 30, 30])
            self.assertEqual(env["_calc_cond_batch_multigpu"](), "untouched")
            return rows, fake["torch"].empty

    def test_only_reduce_selected_batches(self):
        for mode, sizes in (("0", [2, 2, 1]), ("1", [1, 1, 1]), ("split:2", [2, 1, 1])):
            rows, allocate = self.run_steps(mode)
            self.assertEqual([r["chunks"] for r in rows], sizes)
            allocate.assert_not_called()

    def test_pressure_does_not_override_sampler_choice(self):
        rows, allocate = self.run_steps("pressure:768:2")
        self.assertEqual([r["chunks"] for r in rows], [2, 2, 1])
        self.assertEqual([r["held_mib"] for r in rows], [0, 768, 0])
        self.assertEqual(allocate.call_args.args, (768 << 20,))
        self.assertEqual(allocate.call_count, 1)


class WanReplayEvidenceTests(unittest.TestCase):
    def test_standalone_replay_explains_failed_reference(self):
        evidence = Path(__file__).resolve().parents[1] / "evidence"
        original = json.loads((evidence / "windows-wan-131k-mismatch.json").read_bytes())
        reference = json.loads((evidence / "wan-sampler-4090.json").read_bytes())["solo"]
        report = json.loads((evidence / "windows-wan-replay.json").read_bytes())
        self.assertFalse(original["passed"])
        runs = {r["mode"]: r for r in original["runs"]}
        result = verify_wan_replay(report, runs, reference)
        self.assertFalse(result["original_comparison_passed"])
        self.assertEqual(result["split_steps"], [3, 6, 15])
        diff = report["difference"]
        self.assertEqual(diff["pixels"], 33 * 480 * 832)
        self.assertEqual(len(diff["changed_by_frame"]), 33)
        self.assertTrue(all(0 < n <= 480 * 832 for n in diff["changed_by_frame"]))
        self.assertEqual(sum(diff["changed_by_frame"]), diff["changed"])
        forced, pressure, reserve, interrupted = report["replays"]
        self.assertEqual(forced["probe"], "split:3,6,15")
        self.assertEqual(pressure["probe"], "pressure:768:3,6,15")
        samples = pressure["samples"]
        self.assertEqual([r["step"] for r in samples],
                         [s for s in range(1, 21) for _ in range(2 if s in (3, 6, 15) else 1)])
        self.assertEqual([s["latent"] for s in samples[:3]], [s["latent"] for s in reference["samples"][:3]])
        self.assertNotEqual(samples[4]["latent"], reference["samples"][3]["latent"])
        for sample in samples:
            self.assertEqual(sample["free"] < sample["threshold"], sample["held_mib"] > 0)
        with patch.dict(samples[2], natural=2), self.assertRaisesRegex(ValueError, "pressure replay"):
            verify_wan_replay(report, runs, reference)
        with patch.dict(samples[2], free=samples[2]["threshold"]), self.assertRaisesRegex(ValueError, "pressure replay"):
            verify_wan_replay(report, runs, reference)
        with patch.dict(reserve, pixels_sha256=forced["pixels_sha256"]), self.assertRaisesRegex(ValueError, "reserve replay"):
            verify_wan_replay(report, runs, reference)
        with patch.dict(interrupted, token_digest="wrong"), self.assertRaisesRegex(ValueError, "interruption"):
            verify_wan_replay(report, runs, reference)
