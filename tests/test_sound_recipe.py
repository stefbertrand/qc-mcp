"""Portable recipe tests backed by the package catalog, with no device data."""
import unittest

from qc_mcp import catalog
from qc_mcp.sound_recipe import glass_verse

EXAMPLE = "Glass verse. Fixed wah 35 %, echo high-pass 180 Hz, mix 22 %, feedback 28 %."


class SoundRecipeTests(unittest.TestCase):
    def test_selects_models_and_converts_display_units(self):
        plan = glass_verse(EXAMPLE)
        self.assertEqual([(b["row"], b["column"], b["model_id"]) for b in plan["blocks"]],
                         [(0, 0, 9020), (0, 1, 6018)])
        for block, shown in zip(plan["blocks"], plan["display"]):
            for parameter, display in zip(block["parameters"], shown["parameters"]):
                self.assertFalse(parameter["scene_mode"])
                self.assertEqual(len(parameter["wire"]), 8)
                for value in parameter["wire"]:
                    self.assertAlmostEqual(catalog.to_display(block["model_id"], parameter["index"],
                                                               value["value"]), display["value"])
        self.assertEqual(plan["display"][1]["parameters"][0]["unit"], "Hz")

    def test_rejects_bad_range_or_unrecognized_description(self):
        with self.assertRaisesRegex(ValueError, "HIGH PASS"):
            glass_verse(EXAMPLE.replace("180 Hz", "270 Hz"))
        with self.assertRaisesRegex(ValueError, "supported"):
            glass_verse(EXAMPLE.replace("feedback", "tempo"))
        with self.assertRaisesRegex(ValueError, "supported"):
            glass_verse(None)


if __name__ == "__main__":
    unittest.main()
