import unittest

from tools.replay_automatic import read, records, validate, verify_transfer


class AutomaticEvidence(unittest.TestCase):
    def test_transfer_checks_order_samples_and_coverage(self):
        self.assertEqual(len(verify_transfer(records("transfer-4090"))), 2)
        for field, value in (("library", "native"), ("turns", [3, 4]), ("verified_bytes", 0),
                             ("step_ms", [1, 2, 3, float("nan")])):
            rows = records("transfer-4090")
            rows[2][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify_transfer(rows)

    def test_both_devices(self):
        for gpu in (4090, 4070):
            self.assertEqual(len(list(validate(*read(gpu)))), 3)

    def test_bad_reply_missing_grant_or_partial_check(self):
        for label in ("digest", "turns", "verified_bytes", "prompt"):
            runs, buffers = read(4090)
            if label in ("digest", "prompt"):
                runs[3]["samples"][2]["replies"][1][label] = "00"*32
            elif label == "turns":
                runs[2]["final"] = [1, 6]
            else:
                buffers[1][label] -= 1
            with self.subTest(label=label), self.assertRaises(ValueError):
                list(validate(runs, buffers))

    def test_pair_rejects_new_transfers_or_a_divergent_priming_reply(self):
        for gpu in (4090, 4070):
            runs, pressure = read(gpu, warm=True)
            self.assertEqual(len(list(validate(runs, pressure, warm=True))), 3)
            runs[2]["final"][0] += 1
            with self.assertRaises(ValueError):
                list(validate(runs, pressure, warm=True))
            runs[2]["final"][0] -= 1
            runs[5]["prime"][1]["digest"] = "11" * 32
            with self.assertRaises(ValueError):
                list(validate(runs, pressure, warm=True))
