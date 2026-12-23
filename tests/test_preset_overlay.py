"""Catalog overlays use synthetic data and keep unrelated protobuf bytes intact."""
from copy import deepcopy
import unittest

from qc_mcp import protocol
from qc_mcp.preset_overlay import describe_edits, editable, plan_edits


class OverlayTests(unittest.TestCase):
    def setUp(self):
        self.preset = protocol.message_class("RecallPreset", "4.1")().preset
        self.preset.name = "Synthetic overlay"
        model = self.preset.chains.add(row=0).models.add(column=1, hash=5024)
        scene = model.params.add(index=0, scene_mode=True)
        fixed = model.params.add(index=3, scene_mode=False)
        exp = model.params.add(index=1, expression=1, expression_min=0.25, expression_max=0.75)
        for index in range(8):
            scene.param_values.add(float_value=index / 10)
            fixed.param_values.add(float_value=0.5)
            exp.param_values.add(float_value=0.5)
        self.preset.midi_messages.add(type=63, channel=2, param1=7, param2=0, param3=127)
        self.preset.ParseFromString(self.preset.SerializeToString() + b"\xa0\x06\x09")
        self.base = editable(self.preset, [(0, 1, 3), (0, 1, 0)])

    def test_description_and_json_produce_same_scoped_overlay(self):
        edited = deepcopy(self.base)
        edited["parameters"][0]["value"] = 55
        edited["parameters"][1]["value"] = 35
        model = edited["parameters"][0]["model"]
        described = describe_edits(self.base, f"{model} / VOLUME = 55 % [fixe]\n"
                                              f"{model} / COMPRESSION = 35 % [scène A]")
        self.assertEqual(edited, described)
        plan, result = plan_edits(self.preset, 0, self.base, edited)
        self.assertEqual([op["scene"] for op in plan["operations"]], [None, 0])
        expected = type(self.preset)()
        expected.CopyFrom(self.preset)
        fixed, scene = expected.chains[0].models[0].params[1], expected.chains[0].models[0].params[0]
        for value in fixed.param_values:
            value.float_value = 0.55
        scene.param_values[0].float_value = 0.35
        self.assertEqual(result, expected)
        self.assertEqual(len(plan["diff"]), 2)

    def test_rejects_nonactive_scene_exp_and_drift(self):
        edited = deepcopy(self.base)
        edited["parameters"][2]["value"] = 33
        with self.assertRaisesRegex(ValueError, "active scene"):
            plan_edits(self.preset, 0, self.base, edited)
        with self.assertRaisesRegex(ValueError, "without EXP"):
            editable(self.preset, [(0, 1, 1)])
        self.preset.name = "Changed revision"
        with self.assertRaisesRegex(ValueError, "baseline revision"):
            plan_edits(self.preset, 0, self.base, edited)


if __name__ == "__main__":
    unittest.main()
