import hashlib
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from experiment.oversize_probe import benchmark, measure, prompts, validation_prompts


class ProbeTest(unittest.TestCase):
    @patch("experiment.oversize_probe.measure")
    def test_mixed_suite_profile(self, run):
        run.return_value = dict(total_ms=150.42, ttft_ms=23.55, digest="a" * 64)
        with self.assertRaises(ValueError):
            benchmark(123, "mixed", "bad/name")
        run.assert_not_called()
        p = benchmark(123, "mixed", "host-19-2048", "new")
        self.assertEqual([c.args[2] for c in run.call_args_list], [6] + [96] * 12 + [384] * 6)
        self.assertEqual(p["trials"][17], dict(case="new-mixed-17", elapsed_us=150420,
                         first_token_us=23550, output_sha256="a" * 64))

    def test_validation_inputs_are_disjoint(self):
        held_out = set(validation_prompts())
        self.assertEqual(len(held_out), 6)
        self.assertTrue(held_out.isdisjoint(prompts()))

    def test_handoff_pairs_match_native_outputs(self):
        evidence = Path(__file__).resolve().parents[1] / "evidence"
        recorded = json.loads((evidence / "oversize-4090.json").read_bytes())
        paired = json.loads((evidence / "paired-handoffs.json").read_bytes())
        expected = {}
        for seed in ("193", "194", "195"):
            expected["reply-" + seed] = recorded["between_clips"]["reply_sha256"]
            expected["clip-" + seed] = recorded["wan_short"]["outputs"][seed]
        for profile in [paired["baseline"], *paired["candidates"]]:
            rows = profile["trials"]
            self.assertEqual([row["case"] for row in rows], list(expected))
            for row in rows:
                self.assertEqual(row["output_sha256"], expected[row["case"]])
                self.assertGreater(row["elapsed_us"], 0)
                self.assertEqual(row["elapsed_us"] % 1000, 0)

    @patch("experiment.oversize_probe.http.client.HTTPConnection")
    def test_hashes_token_ids_and_text(self, client):
        response = BytesIO(b'data: {"content":"a","tokens":[100]}\n\n'
                           b'data: {"content":"b","tokens":[101]}\n\n'
                           b'data: {"timings":{"prompt_n":3}}\n\ndata: [DONE]\n')
        response.status = 200
        client.return_value.getresponse.return_value = response
        result = measure(12345, prompts()[0], 2)
        expected = hashlib.sha256(json.dumps([[100, 101], "ab"]).encode()).hexdigest()
        self.assertEqual(result["digest"], expected)
        self.assertEqual(result["prompt_tokens"], 3)
        body = json.loads(client.return_value.request.call_args.args[2])
        self.assertFalse(body["cache_prompt"])
        client.assert_called_once_with("127.0.0.1", 12345, timeout=120)

    @patch("experiment.oversize_probe.http.client.HTTPConnection")
    def test_stream_timing_excludes_first_wait_and_coalesced_tokens(self, client):
        for two_events in (True, False):
            data = (b'data: {"content":"ab","tokens":[1,2]}\n'
                    + (b'data: {"content":"c","tokens":[3]}\n' if two_events else b'')
                    + b'data: {"timings":{"prompt_n":3}}\n')
            response = BytesIO(data)
            response.status = 200
            client.return_value.getresponse.return_value = response
            ticks = [0, 2, 2, 2.125, 3] if two_events else [0, 2, 2, 3]
            with patch("experiment.oversize_probe.time.perf_counter", side_effect=ticks):
                row = measure(12345, prompts()[0], 3 if two_events else 2, capture_stream=True)
            self.assertEqual(row["token_events_ms"], [2000, 2125] if two_events else [2000])
            self.assertEqual(row["longest_gap_ms"], 125 if two_events else None)

    @patch("experiment.oversize_probe.http.client.HTTPConnection")
    def test_short_reply_never_retried(self, client):
        response = BytesIO(b'data: {"tokens":[42]}\n')
        response.status = 200
        client.return_value.getresponse.return_value = response
        with self.assertRaises(RuntimeError):
            measure(12345, prompts()[1], 96)
        client.return_value.request.assert_called_once()
        client.return_value.close.assert_called_once()
