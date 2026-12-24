import json
import unittest

from tools.replay_automatic import (ROOT, check_sparse_pressure, grid_transfers, guarded_transfers,
                                    read, records,
                                    sparse_controls, validate,
                                    verify_dispatch, verify_grid, verify_idle, verify_poll, verify_votes,
                                    verify_recovery, verify_render, verify_sampling, verify_solo,
                                    verify_sparse, verify_transfer)


class AutomaticEvidence(unittest.TestCase):
    def test_join_requires_residency_and_an_actual_return(self):
        for gpu in (4070, 4090):
            def inputs():
                return [records(f"join-{case}-{gpu}") for case in ("models", "gates", "pressure")]

            self.assertEqual(len(verify_idle(*inputs(), gpu, True)[0]), 3)
            for group, index, key, value in ((0, 2, "before", [1, 1]), (0, 3, "final", [2, 2]),
                                             (0, 3, "resident", ["active", "parked"]), (1, 1, "turns", [3, 1]),
                                             (1, 2, "warm", [2, 2]), (2, 0, "library", "unrecorded")):
                data = inputs()
                data[group][index][key] = value
                with self.subTest(gpu=gpu, key=key), self.assertRaises(ValueError):
                    verify_idle(*data, gpu, True)

    def test_idle_requires_distinct_grants_full_histories_and_pressure(self):
        for gpu in (4070, 4090):
            def inputs():
                return [records(f"idle-{case}-{gpu}") for case in ("models", "gates", "pressure")]

            self.assertEqual(len(verify_idle(*inputs(), gpu)[0]), 3)
            for group, index, key, value in ((0, 2, "before", [3, 3]), (0, 3, "resident", ["active", "parked"]),
                                             (1, 1, "turns", [2, 2]), (1, 3, "verified_bytes", 0),
                                             (2, 2, "library", "native")):
                data = inputs()
                data[group][index][key] = value
                with self.subTest(gpu=gpu, key=key), self.assertRaises(ValueError):
                    verify_idle(*data, gpu)
            data = inputs()
            data[0][2]["prime"][1]["digest"] = "01" * 32
            with self.assertRaises(ValueError):
                verify_idle(*data, gpu)
            data = inputs()
            data[1][-1]["recovery"][-1]["turns"] = [6, 6]
            with self.assertRaises(ValueError):
                verify_idle(*data, gpu)

    def test_poll_requires_real_handoffs_recovery_and_native_replies(self):
        for gpu, replies in ((4090, 90), (4070, 18)):
            def inputs():
                return records(f"poll-{gpu}"), records(f"poll-models-{gpu}")

            self.assertEqual(verify_poll(*inputs(), gpu), replies)
            for index, field, value in ((1, "during_poll", ["parked"] * 2), (2, "turns", [3, 3]),
                                        (3, "verified_bytes", 0), (4, "library", "native")):
                rows, models = inputs()
                rows[index][field] = value
                with self.subTest(gpu=gpu, field=field), self.assertRaises(ValueError):
                    verify_poll(rows, models, gpu)
            rows, models = inputs()
            rows[-1]["recovery"][-1]["turns"] = [7, 7]
            with self.assertRaises(ValueError):
                verify_poll(rows, models, gpu)
            rows, models = inputs()
            models[-1]["samples"][-1]["replies"][0]["digest"] = "01" * 32
            with self.assertRaises(ValueError):
                verify_poll(rows, models, gpu)
            rows, models = inputs()
            models[-1]["final"] = [4, 4]
            with self.assertRaises(ValueError):
                verify_poll(rows, models, gpu)

    def test_cutoff_requires_both_layouts_and_original_prompt_histories(self):
        dense, sparse, models = (records(f"cutoff-{name}-4090") for name in ("dense", "sparse", "models"))
        self.assertEqual(len(guarded_transfers(dense, sparse, models)), 2)
        with self.assertRaises(ValueError):
            guarded_transfers(dense, dense, models)
        with self.assertRaises(ValueError):
            guarded_transfers(dense[1:], sparse, models)
        models[1]["samples"][3]["replies"][1]["digest"] = "aa" * 32
        with self.assertRaises(ValueError):
            guarded_transfers(dense, sparse, models)

    def test_sparse_transfer_receipts_and_detected_corruptions(self):
        sparse, dense = records("grid-sparse-4090"), records("grid-dense-4090")
        fault = json.loads((ROOT / "auto-grid-damage-4090.json").read_text())
        self.assertEqual(len(grid_transfers(sparse, dense, fault)), 2)
        with self.assertRaises(ValueError):
            grid_transfers(dense, sparse, fault)
        with self.assertRaises(ValueError):
            grid_transfers(sparse, dense, {**fault, "verified_bytes": 0})
        fault["detected"].pop()
        with self.assertRaises(ValueError):
            grid_transfers(sparse, dense, fault)

    def test_sliced_scans_and_contiguous_fill_probes(self):
        for gpu in (4070, 4090):
            record = json.loads((ROOT / f"auto-grid-scan-{gpu}.json").read_text())
            self.assertEqual(len(verify_votes(record, gpu)), 10)
            for field in ("scans", "fill_votes", "corrupted_offsets"):
                with self.assertRaises(ValueError):
                    verify_votes({**record, field: 0}, gpu)
            record["timings"][1]["after"].pop()
            with self.assertRaises(ValueError):
                verify_votes(record, gpu)

    def test_restores_keep_all_grants_and_mixed_native_references(self):
        def inputs():
            return [records(f"grid-{name}-4090") for name in ("pilot", "pair", "mixed", "pressure")]

        self.assertEqual(len(verify_grid(*inputs())), 8)
        for trial, row, field, value in ((0, 3, "final", [3, 3]), (1, 1, "final", [3, 3]),
                                         (2, 2, "contexts", [32768, 32768]),
                                         (3, 5, "verified_bytes", 0)):
            data = inputs()
            data[trial][row][field] = value
            with self.assertRaises(ValueError):
                verify_grid(*data)
        data = inputs()
        data[2][0]["independent"][-1]["digest"] = "00" * 32
        with self.assertRaises(ValueError):
            verify_grid(*data)

    def test_recovery_requires_exclusive_growth_and_stable_reentry(self):
        for gpu in (4090, 4070):
            self.assertEqual(len(verify_recovery(records(f"recovery-{gpu}"))), 3)
        for index, field, value in ((0, "library", "00"*32), (1, "verified_bytes", 0),
                                    (2, "turns", [8, 9]), (3, "step_ms", [1]*5),
                                    (6, "scenario", "recovery")):
            rows = records("recovery-4090")
            rows[index][field] = value
            with self.subTest(index=index, field=field), self.assertRaises(ValueError):
                verify_recovery(rows)
        for i, field, value in ((0, "turns", [4, 4]), (2, "ms", float("nan")),
                                (3, "turns", [6, 4]), (6, "turns", [11, 11])):
            rows = records("recovery-4070")
            rows[i]["recovery"][4][field] = value
            with self.subTest(index=i, field=field), self.assertRaises(ValueError):
                verify_recovery(rows)
        rows = records("recovery-4070")
        rows[1]["recovery"].pop()
        with self.assertRaises(ValueError):
            verify_recovery(rows)

    def test_sparse_handoffs_require_native_tokens_and_matching_contexts(self):
        def inputs():
            return (records("sparse-4090"), records("mixed-4090"), records("sparse-pressure-4090"))

        self.assertEqual(len(verify_sparse(*inputs())), 5)
        linux = records("sparse-solo-4070")
        self.assertEqual(len(verify_solo(linux)), 2)
        check_sparse_pressure(records("sparse-pressure-4070"), linux[1]["library"])
        for group, i, key, bad in ((0, 1, "final", [4, 3]), (0, 2, "contexts", [8192, 8192]),
                                   (0, 2, "parked_commit", 0), (1, 0, "independent", []),
                                   (1, 1, "mixed", False), (1, 2, "library", "00"*32),
                                   (2, 3, "verified_bytes", 1), (2, 1, "sparse", False)):
            rows = inputs()
            rows[group][i][key] = bad
            with self.subTest(group=group, key=key), self.assertRaises(ValueError):
                verify_sparse(*rows)
        for field in ("prime", "warmups", "independent", "samples"):
            rows = inputs()
            if field == "independent":
                reply = rows[1][0][field][-1]
            elif field == "samples":
                reply = rows[1][2][field][-1]["replies"][1]
            else:
                reply = rows[0][2][field][0]
            reply["digest"] = "00"*32
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify_sparse(*rows)

    def test_sparse_controls_reject_unmatched_builds_or_engine_settings(self):
        dense, solo, pair = [records("sparse-" + label + "4090") for label in ("dense-", "solo-", "")]
        self.assertEqual(len(sparse_controls(dense, solo, pair)[1]), 3)
        dense[0]["sparse"] = True
        with self.assertRaises(ValueError):
            sparse_controls(dense, solo, pair)
        dense[0].pop("sparse")
        for r in solo:
            r["fit"] = False
        with self.assertRaises(ValueError):
            sparse_controls(dense, solo, pair)

    def test_transfer_checks_order_samples_and_coverage(self):
        self.assertEqual(len(verify_transfer(records("transfer-4090"))), 2)
        for field, value in (("library", "native"), ("turns", [3, 4]), ("verified_bytes", 0),
                             ("step_ms", [1, 2, 3, float("nan")])):
            rows = records("transfer-4090")
            rows[2][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify_transfer(rows)

    def test_render_requires_the_interruption_and_matching_outputs(self):
        rows = records("render-4070")
        self.assertEqual(len(verify_render(rows)), 2)
        for part, i, field, value in (
                ("renders", 0, "frames", 8), ("renders", 1, "turns", [3, 2]),
                ("renders", 1, "rgb", "00"*32), ("renders", 1, "step", 22),
                ("replies", 0, "tokens", 0), ("replies", 2, "digest", "01"*32),
                ("replies", 2, "ms", float("inf"))):
            rows = records("render-4070")
            rows[2][part][i][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify_render(rows)
        rows = records("render-4070")
        rows[-1]["replies"].pop()
        with self.assertRaises(ValueError):
            verify_render(rows)
        rows = records("render-4070")
        rows[0], rows[1] = rows[1], rows[0]
        with self.assertRaises(ValueError):
            verify_render(rows)

    def test_dispatch_requires_all_samples_and_kernel_counts(self):
        rows = records("dispatch-4070")
        self.assertEqual(len(verify_dispatch(rows)), 3)
        for k in ("increments", "single_ns", "four_ns", "launch_ns"):
            trial = records("dispatch-4070")
            trial[3]["samples"][4][k] = 0
            with self.subTest(field=k), self.assertRaises(ValueError):
                verify_dispatch(trial)
        rows[1]["samples"].pop()
        with self.assertRaises(ValueError):
            verify_dispatch(rows)

    def test_solo_matched_settings_prompts_and_output(self):
        for gpu in (4070, 4090):
            self.assertIn("native", verify_solo(records(f"solo-{gpu}")))
        for field, value in [("prompt", "ab"*32), ("prompt_tokens", 9), ("count", 32),
                             ("ttft_ms", -1), ("digest", "00"*32)]:
            rows = records("solo-4090")
            rows[2]["samples"][3][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify_solo(rows)
        rows = records("solo-fit-4090")
        self.assertIn("native", verify_solo(rows))
        rows[2]["fit"] = False
        with self.assertRaises(ValueError):
            verify_solo(rows)
        rows = records("solo-4070")
        rows[1]["threads"] += 1
        with self.assertRaises(ValueError):
            verify_solo(rows)

    def test_fixed_input_requires_whole_view_and_release_in_both_rounds(self):
        rows = records("fixed-4090")
        self.assertEqual(len(verify_solo(rows, fixed=True)), 3)
        for index in (2, 3):
            for field, bad in (("extent", 12*2**30), ("bytes", 1), ("released", False)):
                rows = records("fixed-4090")
                rows[index]["registration"][field] = bad
                with self.subTest(index=index, field=field), self.assertRaises(ValueError):
                    verify_solo(rows, fixed=True)
        rows = records("fixed-4090")
        rows[0]["registration"] = rows[2]["registration"]
        with self.assertRaises(ValueError):
            verify_solo(rows, fixed=True)

    def test_sampling_matches_profiles_across_engine_settings(self):
        active = records("sample-4090")
        bypass = records("bypass-4090")
        self.assertEqual(verify_sampling(active, bypass)[1], [4, 5, 9])
        for r in active:
            r["samples"][0]["prompt"] = "ab"*32
        with self.assertRaises(ValueError):
            verify_sampling(active, bypass)
        active = records("sample-4090")
        for i in (1, 4):
            active[i]["library"] = "ab"*32
        with self.assertRaises(ValueError):
            verify_sampling(active, bypass)

    def test_bypass_is_not_a_successful_registration(self):
        rows = records("bypass-4090")
        self.assertEqual(len(verify_solo(rows, bypass=True)), 3)
        with self.assertRaises(ValueError):
            verify_solo(rows, fixed=True)
        with self.assertRaises(ValueError):
            verify_solo(records("fixed-4090"), bypass=True)
        for index in (2, 3):
            for field, bad in (("queries", 1), ("observed", 0), ("bypassed", False),
                               ("released", True), ("bytes", 28852861568)):
                rows = records("bypass-4090")
                rows[index]["registration"][field] = bad
                with self.subTest(index=index, field=field), self.assertRaises(ValueError):
                    verify_solo(rows, bypass=True)
        rows = records("bypass-4090")
        for r in rows:
            r["fit"] = False
        with self.assertRaises(ValueError):
            verify_solo(rows, bypass=True)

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
