import json
from pathlib import Path
import sys
from threading import Barrier
import unittest
from unittest.mock import patch

from tools.replay_automatic import records
from tools.replay_fanout import WORKERS, paired, guards, finish

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]/"experiment"), *sys.path]):
    from auto_fanout import burst, prompt
    from oversize_probe import measure


class LocalFanout(unittest.TestCase):
    def test_tasks_share_input_but_use_distinct_slots(self):
        overlap = Barrier(4)

        def serve(port, text, n, slot):
            overlap.wait(timeout=5)
            return {"routed": (port, slot), "input": text, "n": n}

        replies = burst([8200, 8201], 1, False, 2, serve)
        for i, reply in enumerate(replies):
            self.assertEqual(reply["task"], i)
            self.assertEqual(reply["routed"], (8200+i % 2, i//2))
            self.assertEqual(reply["input"], prompt(i, 1))
            self.assertEqual(reply["n"], 128)
        self.assertEqual(len({r["input"] for r in replies}), 4)
        self.assertNotEqual(prompt(0, 0), prompt(0, 1))

    def test_single_slot_and_serial_routing(self):
        replies = burst([8200, 8201], 0, True, 1,
                        lambda port, text, n, slot: dict(address=(port, slot)))
        self.assertEqual([r["address"] for r in replies], [(8200, 0), (8201, 0)] * 2)

    def test_last_token_includes_dispatch_time(self):
        self.assertEqual(finish([dict(offset=12, total_ms=17), dict(offset=0, total_ms=23)]), 29)

    @patch("http.client.HTTPConnection")
    def test_stream_requires_slot_and_all_tokens(self, connection):
        client = connection.return_value
        response = client.getresponse.return_value.__enter__.return_value
        response.status = 200
        for slot, tokens, valid in ((0, [2, 3], True), (1, [2, 3], False), (0, [2], False)):
            event = dict(content="ok", id_slot=slot, tokens=tokens, timings=dict(prompt_n=1))
            response.__iter__.return_value = [b"data: " + json.dumps(event).encode()]
            with patch.dict("os.environ", LLAMA_API_KEY="unused-for-local-slot"):
                if valid:
                    self.assertEqual(measure(8000, "hi", 2, slot=0)["prompt_tokens"], 1)
                else:
                    with self.assertRaises(RuntimeError):
                        measure(8000, "hi", 2, slot=0)
            data, headers = client.request.call_args.args[2:]
            self.assertNotIn("Authorization", headers)
            self.assertEqual(json.loads(data)["id_slot"], 0)
            self.assertFalse(json.loads(data)["cache_prompt"])
        self.assertEqual(client.close.call_count, 3)

    def test_replay_both_devices(self):
        for gpu in WORKERS:
            paired(records(f"fanout-paired-{gpu}"), gpu)
            guards(records(f"fanout-guard-{gpu}"), gpu)

    def test_malformed_comparisons(self):
        for field, value in (("total_ms", float("inf")), ("offset", -1), ("task", 1),
                             ("digest", "f"*64), ("server", 1), ("prompt_tokens", 195)):
            rows = records("fanout-paired-4070")
            rows[2]["batches"][0][0][field] = value
            with self.assertRaises(ValueError, msg=field):
                paired(rows, 4070)
        for field, value in (("slots", 1), ("history", [[["active", 2]]] * 3),
                             ("delay_ms", 0), ("library", "native"), ("serial", True)):
            rows = records("fanout-paired-4090")
            rows[2][field] = value
            with self.assertRaises(ValueError, msg=field):
                paired(rows, 4090)

    def test_scratch_needs_exhaustion_and_readback(self):
        for field, value in (("filled", [3, 3]), ("turns", [2, 1]), ("scratch_mib", 1),
                             ("requests_per_client", 16), ("verified_bytes", 0)):
            rows = records("fanout-guard-4070")
            rows[-1][field] = value
            with self.assertRaises(ValueError, msg=field):
                guards(rows, 4070)
