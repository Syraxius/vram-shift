import json
from pathlib import Path
from types import SimpleNamespace
import sys
from threading import Barrier
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.replay_automatic import records
from tools.replay_fanout import (MUSE, WORKERS, finish, guards, immediate, paired,
                                 pressure_checks, same_server, shared_pool)

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]/"experiment"), *sys.path]):
    from auto_fanout import burst, model_digest, parse_waits, prompt, server_options, verify_context
    from oversize_probe import measure


class LocalFanout(unittest.TestCase):
    def test_wrong_model_is_rejected(self):
        with TemporaryDirectory() as temp:
            file = Path(temp)/"model"
            file.write_bytes(b"first")
            first = model_digest(file, None)
            self.assertEqual(model_digest(file, first.upper()), first)
            file.write_bytes(b"second")
            with self.assertRaises(ValueError):
                model_digest(file, first)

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

    def test_crossover_requires_correct_starts_and_bounded_waits(self):
        self.assertEqual(parse_waits(b"VSPACING 2B 0\nVSPACING 2B 64\n", "2B"), [64])
        for text in (b"", b"VSPACING 1A 0", b"VSPACING 2B 1",
                     b"VSPACING 2B 0\nVSPACING 2B 65", b"VSPACING 2B 0\nVSPACING 2B 0"):
            with self.assertRaises(RuntimeError):
                parse_waits(text, "2B")
        with self.assertRaises(RuntimeError):
            parse_waits(b"VSPACING 1A 0\nVSPACING 1A 1", "1A")

    def test_uneven_work_is_not_padded_or_reassigned(self):
        rows = burst([8200, 8201], 1, False, 1,
                     lambda p, text, n, slot: dict(input=text, output=n, slot=slot), uneven=True)
        self.assertEqual([r["generated"] for r in rows], [64, 256, 96, 160])
        self.assertEqual([r["output"] for r in rows], [64, 256, 96, 160])
        self.assertEqual([r["server"] for r in rows], [0, 1, 0, 1])
        self.assertTrue(all(r["slot"] == 0 and r["input"].count("queue.submit") == 48 for r in rows))
        self.assertNotEqual(rows[0]["input"], prompt(0, 0, True))

    def test_context_pool_does_not_multiply_with_slots(self):
        cfg = SimpleNamespace(shared_kv=True, context_pool=131072, mmproj=None, lora=None)
        for slots in (1, 4):
            n, extra = server_options(cfg, slots)
            self.assertEqual(n, 131072)
            self.assertIn("--kv-unified", extra)
            self.assertEqual(extra[extra.index("--kv-unified-per-slot")+1], "131072")
            props = dict(default_generation_settings=dict(n_ctx=n), total_slots=slots)
            verify_context(props, slots, n)
            with self.assertRaises(RuntimeError):
                verify_context(props, slots+1, n)
            with self.assertRaises(RuntimeError):
                verify_context(props, slots, n // 2)
        cfg.context_pool = None
        with self.assertRaises(ValueError):
            server_options(cfg, 4)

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

    def test_batching_controls(self):
        for gpu in WORKERS:
            paired(records(f"fanout-single-{gpu}"), gpu, 1)
            immediate(records(f"fanout-immediate-{gpu}"), gpu)
            pressure_checks(gpu)
            for category in ("shared", "queue"):
                data = records(f"fanout-{category}-{gpu}")
                results = same_server(data, gpu, category == "queue")
                self.assertEqual([r[-1] for r in results], [16, 16])
        glimmer = records("fanout-glimmer-4090")
        results = same_server(glimmer, 4090, True, MUSE)
        # Preserve the application-level variation and the unmatched digest.
        self.assertEqual([r[-2:] for r in results], [(0, 16), (1, 15)])
        glimmer[3]["model_sha256"] = "a"*64
        with self.assertRaises(ValueError):
            same_server(glimmer, 4090, True, MUSE)

    def test_constant_pool_requires_the_same_total_and_slot_limits(self):
        for gpu, expected in ((4090, (5, 24)), (4070, (6, 16))):
            series = [records(f"fanout-pool{suffix}-{gpu}")
                      for suffix in ("", "-variance", "-serial")]
            self.assertEqual(shared_pool(*series, gpu)[1:], expected)
            for field, value in (("context_pool", 1), ("slot_context", 1), ("shared_kv", False),
                                 ("server_sha256", "b"*64)):
                row = series[1][1]
                original, row[field] = row[field], value
                with self.assertRaises(ValueError, msg=field):
                    shared_pool(*series, gpu)
                row[field] = original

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
