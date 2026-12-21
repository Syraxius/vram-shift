"""Local-only preflight tests. No deployment, network, app startup or render."""
from itertools import product
import json
import unittest
from unittest.mock import Mock

from experiment.scene_plan import CHOICES, direction, plan, prompt, verify_render
from experiment.residency import Broker, INFERENCE_LIMIT, LIMIT, Report


class InferencePreparation(unittest.TestCase):
    def test_render_must_match_the_submitted_job(self):
        graph = {"9": {"inputs": {"width": 640, "height": 512}}, "14": {"inputs": {"seed": 42}}}
        metadata = json.dumps(graph)
        valid = dict(format="PNG", size=(640, 512), info={"prompt": metadata})
        image = Mock(**valid)
        verify_render(image, graph)
        image.verify.assert_called_once_with()
        for change in (dict(format="JPEG"), dict(size=(512, 640)), dict(info={}),
                       dict(info={"prompt": metadata.replace("42", "43")}),
                       dict(info={"prompt": "{"})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify_render(Mock(**(valid | change)), graph)

    def test_full_size_reports_are_scoped_to_the_large_test(self):
        base = Broker(None)
        large = Broker(None, inference=True)
        self.assertEqual(base.limit, LIMIT)
        self.assertEqual(large.limit, INFERENCE_LIMIT)
        event = f"copied 1 4096 {15 << 30} {20 << 30} 33 3 56 1"
        self.assertEqual(Report.parse(event, "copied", 1, large.limit).charge, 20 << 30)
        with self.assertRaises(RuntimeError):
            Report.parse(event, "copied", 1, base.limit)
        with self.assertRaises(RuntimeError):
            Report.parse(event.replace("4096", "4097"), "copied", 1, large.limit)
        with self.assertRaises(RuntimeError):
            Report.parse(event.replace(str(20 << 30), str((20 << 30) + 1)), "copied", 1, large.limit)

    def test_choices_are_bounded_and_retain_test_subject(self):
        schema = direction()["response_format"]["json_schema"]["schema"]
        self.assertEqual(schema["required"], list(CHOICES))
        self.assertFalse(schema["additionalProperties"])
        for values in product(*CHOICES.values()):
            description = prompt(dict(zip(CHOICES, values)))
            self.assertIn("red enamel teapot", description)
            self.assertIn("ivory ceramic cup", description)

    def test_graph_is_self_contained(self):
        graph = plan("teapot", "Test scene")
        self.assertEqual(graph["5"]["inputs"]["prompt"], "Test scene")
        self.assertEqual(graph["16"]["inputs"]["filename_prefix"], "vramshift/teapot/01-teapot")
        self.assertEqual(graph["14"]["inputs"]["seed"], 42)

    def test_model_cannot_supply_commands_paths_or_extra_fields(self):
        choice = {k: values[0] for k, values in CHOICES.items()}
        for bad in [None, {}, dict(choice, file="another-project"),
                    dict(choice, medium="../../"), dict(choice, light=["anything"])]:
            with self.assertRaises(ValueError):
                prompt(bad)
        for folder in ("../projects", "001-existing-work", "teapot/other"):
            with self.assertRaises(ValueError):
                plan(folder, prompt(choice))
