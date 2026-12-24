import itertools
import unittest

from experiment.route_plan import compile_pages, compile_runs, coverage, spans


class RangePlans(unittest.TestCase):
    def test_every_offset_and_tail_reassembles(self):
        src = bytes(range(73))
        for width in (1, 2, 7, 16, 17, 64):
            for start, stop in itertools.combinations(range(len(src)+1), 2):
                pieces = []
                for page, off, n in spans(start, stop-start, width):
                    self.assertTrue(0 <= off < off+n <= width)
                    i = page*width+off
                    pieces.append(src[i:i+n])
                self.assertEqual(b"".join(pieces), src[start:stop])

    def test_ranked_pages_against_every_alternative(self):
        trace = [(1, 2), (15, 2), (19, 7), (2, 6), (7, 5), (3, 6), (5, 20)]
        for width in range(3, 10):
            pages = range(26 // width)
            for n in range(len(pages)+1):
                got = compile_pages(trace, 26, n*width+1, width)
                self.assertLessEqual(len(got), n)
                self.assertTrue(set(got).issubset(pages))
                best = max(coverage(trace, alt, width)["covered_bytes"]
                           for alt in itertools.combinations(pages, n))
                self.assertEqual(coverage(trace, got, width)["covered_bytes"], best)

    def test_mixed_sources_and_incomplete_page(self):
        self.assertEqual(compile_pages([(8, 3)], 11, 12, 4), [])
        self.assertEqual(coverage([(3, 6), (0, 4)], [0, 2], 4),
                         dict(requests=2, runs=4, requested_bytes=10, covered_bytes=6,
                              whole_request_bytes=4))
        for bad in [(-1, 5), (0, 0), (1, -3), (17, 3)]:
            with self.assertRaises(ValueError):
                compile_pages([bad], 18, 4, 4)

    def test_boundary_cost_and_price_certificate(self):
        for width in (2, 3, 4, 5):
            for end in range(10, 15):
                trace = [(0, end), (1, 5), (3, end-4), (end-1, 1)]
                pages = range(end//width)
                for cost in (0, 1, 2, 7, 51):
                    def score(chosen):
                        metrics = coverage(trace, chosen, width)
                        return metrics["covered_bytes"] - cost*(metrics["runs"]-len(trace))

                    best = 0
                    for n in range(len(pages)+1):
                        best = max(best, max(map(score, itertools.combinations(pages, n))))
                        selected, gain, bound = compile_runs(trace, end, n*width, cost, width)
                        self.assertEqual(sorted(set(selected)), selected)
                        self.assertTrue(set(selected).issubset(pages))
                        self.assertLessEqual(len(selected), n)
                        self.assertEqual(gain, score(selected))
                        self.assertLessEqual(gain, best)
                        self.assertLessEqual(best, bound)
        self.assertEqual(compile_runs([], 2, 0, 1), ([], 0, 0))
        for args in [([], 1, 1, -1), ([(1, 2)], 2, 2, 1)]:
            with self.assertRaises(ValueError):
                compile_runs(*args)

    def test_route_receipts(self):
        from tools.replay_routes import plan, records, validate

        plans = plan()
        rows = records()
        self.assertEqual(sum(n for _, n, _ in validate(rows, plans)), 108)
        for path, key, value in [("registration", "released", False),
                                 ("warmup", "digest", "x"),
                                 ("counters", "device_bytes", 1),
                                 ("counters", "commands", 42093)]:
            damaged = records()
            damaged[-2][path][key] = value
            with self.assertRaises(ValueError):
                validate(damaged, plans)
        rows[-1]["samples"][-1]["digest"] = "x"
        with self.assertRaises(ValueError):
            validate(rows, plans)
