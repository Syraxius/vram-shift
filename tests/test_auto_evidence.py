import unittest

from tools.replay_automatic import read, validate


class AutomaticEvidence(unittest.TestCase):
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
