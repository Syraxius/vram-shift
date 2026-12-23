"""Cross-check the clocks, repeated cases, device controls and policy reports."""
import json
import unittest

from tools.replay_planning import ARCHIVE, cases, finish, LINUX, replay, total


class Planning(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(ARCHIVE.read_bytes())

    def test_hardware_replays(self):
        records = replay(self.data)
        self.assertEqual(total(records, ("packed", "packed2"), "serial"), 62013760)
        self.assertEqual(total(records, ("split", "split2"), "concurrent"), 42098852)
        for name in LINUX:
            run = self.data["linux"][name]
            for group, proof in zip(run["rounds"], run["screen"]["rounds"], strict=True):
                for mode in ("serial", "concurrent"):
                    self.assertEqual(sum(finish(case[mode]) for case in group), proof[mode+"_us"])
            if "holdout" in run:
                h = run["holdout"]
                self.assertLess(finish(h["concurrent"]), finish(h["serial"]))
        d = self.data["linux_checks"]
        self.assertTrue(d["hardware"]["passed"])
        self.assertLess(d["pressure"]["free_before_second_mib"], d["pressure"]["each_mib"])
        self.assertEqual(d["pressure"]["verified_bytes"], 5120 << 20)
        self.assertEqual(d["plain"]["output_sha256"], d["allocator"]["output_sha256"])
        self.assertEqual((d["plain"]["types"], d["allocator"]["types"]), ([2,2], [3,3]))

    def test_corrupt_input(self):
        for field, value in (("sent_us",0), ("outputs",["f"*64]*2), ("free_mib",500)):
            doc=json.loads(ARCHIVE.read_bytes())
            cases(doc["linux"]["split2"])[2]["concurrent"][field]=value
            with self.assertRaises(ValueError):
                replay(doc)
        self.data["windows"]["separate"]["rounds"][1]["owners"]=1
        with self.assertRaises(ValueError):
            replay(self.data)
