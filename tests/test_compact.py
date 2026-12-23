import json
import unittest

from tools.replay_compact import ARCHIVE, validate


class CompactEvidence(unittest.TestCase):
    def test_matched_work_and_corruption(self):
        data = json.loads(ARCHIVE.read_text())
        for suite in ("resident", "repeat", "handoff"):
            rows = data["trials"][suite]
            validate(rows, suite == "handoff")
            for bad in (rows[:-1], [rows[1], *rows[1:]],
                        [dict(rows[0], verified=rows[0]["verified"]-1), *rows[1:]]):
                with self.assertRaises(ValueError):
                    validate(bad, suite == "handoff")
