import threading
import unittest
from unittest.mock import Mock, patch

from qc_mcp import protocol as P, server
from qc_mcp.transport import QCError
from qc_mcp.wah_routing import describe, set_split_balance_scenes, set_wah_stop


class WahRoutingTests(unittest.TestCase):
    firmware = "4.1.1"

    def setUp(self):
        self.addCleanup(P.set_version, P.active_version())
        P.set_version(self.firmware)
        self.preset = P.message_class("RecallPreset")().preset
        self.preset.name = "LAB"
        self.preset.modified_version.append("4.0.0")
        self.preset.oldest_compatible_version.append("4.0.0")
        self.qc = Mock(device_type="ATMA", firmware=self.firmware,
                       protocol_version_verified=True, _io_lock=threading.RLock())
        self.qc.next_request_id.return_value = 101
        self.qc.get_setlist_position.return_value = {
            "folder_key": "/media/p4/Presets/My Presets", "position": 32,
        }
        self.qc.get_current_preset.side_effect = lambda: type(self.preset).FromString(
            self.preset.SerializeToString())
        for _ in range(4):
            self.preset.chains.add()
            self.preset.bypass.add()
        for row in (0, 1):
            block = self.preset.chains[row].models.add(hash=9020)
            block.bypass_expression.add(expression_max=1)
            block.params.add(expression=1, expression_min=.2, expression_max=.85)
            bp = self.preset.bypass[row].colBypass.add(sceneMode=True)
            for _ in range(8):
                bp.sceneBypass.add(bypass=True)

    def test_exp_stop_preserves_position_and_other_wah(self):
        def send(command, grid):
            self.assertEqual(command, "Grid")
            update = grid.preset.chains[0]
            self.assertEqual(update.row, 1)
            block = self.preset.chains[1].models[0]
            block.bypass_expression[0].CopyFrom(update.models[0].bypass_expression[0])
            block.expression_bypass_info.extend(update.models[0].expression_bypass_info)
            # The device restamps a preset last saved on an older CorOS.
            self.preset.modified_version[:] = [self.firmware]
            self.preset.oldest_compatible_version[:] = [self.firmware]

        self.qc.send.side_effect = send
        p = self.preset.chains[1].models[0].params[0].SerializeToString()
        self.assertTrue(set_wah_stop(self.qc, "LAB", 32, 1, 0)["changed"])
        self.assertEqual(p, self.preset.chains[1].models[0].params[0].SerializeToString())
        self.assertEqual(describe(self.preset)["wahs"][0]["bypass"], [])
        self.assertEqual(describe(self.preset)["wahs"][1]["bypass"][0]["delay_ms"], 300)

    def test_stop_refuses_wah_active_in_any_scene(self):
        self.preset.bypass[1].colBypass[0].sceneBypass[3].bypass = False
        with self.assertRaisesRegex(QCError, "all eight"):
            set_wah_stop(self.qc, "LAB", 32, 1, 0)
        self.qc.send.assert_not_called()

    def test_stop_accepts_a_moving_compressor_meter(self):
        meter = self.preset.chains[0].models.add(hash=5001)
        for _ in range(7):
            meter.params.add().param_values.add().float_value = .5
        moving = 6  # GAIN REDUCTION

        def send(command, grid):
            update = grid.preset.chains[0].models[0]
            block = self.preset.chains[1].models[0]
            block.bypass_expression[0].CopyFrom(update.bypass_expression[0])
            del block.expression_bypass_info[:]
            block.expression_bypass_info.extend(update.expression_bypass_info)
            meter.params[moving].param_values[0].float_value = .7

        self.qc.send.side_effect = send
        self.assertTrue(set_wah_stop(self.qc, "LAB", 32, 1, 0)["changed"])
        moving = 0  # A knob that nobody asked to change
        with self.assertRaisesRegex(QCError, "readback differed"):
            set_wah_stop(self.qc, "LAB", 32, 1, 0, delay_ms=400)

    def test_splitter_requires_an_active_split(self):
        with self.assertRaisesRegex(QCError, "no active split"):
            set_split_balance_scenes(self.qc, "LAB", 32, 0, 0, list("AAABAAAB"))
        self.qc.send.assert_not_called()

    def test_splitter_uses_assignment_then_confirmed_scene_writes(self):
        c = self.preset.chains[0]
        c.split_control_points.add(split=0, mix=4)
        combined = c.combined_splitter.add(hash=10004)
        combined.params.add().param_values.add().float_value = 0
        combined.params.add().param_values.add().float_value = 0
        balance = combined.params.add()
        legacy = c.splitter.add(hash=10002).params.add()
        c.splitter[0].params.add()  # The device can retain auxiliary legacy params.
        c.splitter[0].params.add()
        for _ in range(8):
            balance.param_values.add().float_value = 0
            legacy.param_values.add().float_value = 0
        scene = P.message_class("Scene")(selected_scene=4)
        self.qc.read_state.side_effect = lambda *a, **k: type(scene).FromString(scene.SerializeToString())
        self.qc.confirm_scene.side_effect = lambda i: setattr(scene, "selected_scene", i)
        writes = []

        def send(command, grid):
            update = grid.preset.chains[0].combined_splitter[0].params[0]
            self.assertEqual(update.index, 2)
            if update.scene_mode:
                self.assertFalse(update.param_values)
                balance.scene_mode = legacy.scene_mode = True
            else:
                writes.append(scene.selected_scene)
                for p in (balance, legacy):
                    p.param_values[scene.selected_scene].CopyFrom(update.param_values[0])

        self.qc.send.side_effect = send
        self.assertTrue(set_split_balance_scenes(self.qc, "LAB", 32, 0, 0,
                                                list("AAABAAAB"))["changed"])
        self.assertEqual(writes, [3, 7])
        self.assertEqual(scene.selected_scene, 4)
        self.assertEqual(describe(self.preset)["splitters"][0]["balance_raw"],
                         [0, 0, 0, 1, 0, 0, 0, 1])


class WahRouting42Tests(WahRoutingTests):
    firmware = "4.2.0"


class WahRoutingGateTests(unittest.TestCase):
    def test_accepts_only_known_mini_firmware(self):
        for device, firmware, verified, accepted in (
                ("ATMA", "4.1.1", True, True), ("ATMA", "4.2.0", True, True),
                ("ATMA", "4.2.0", False, False), ("ATMA", "4.1.0", True, False),
                ("ATMA", "4.3.0", True, False), ("QC", "4.2.0", True, False)):
            qc = Mock(device_type=device, firmware=firmware, _io_lock=threading.RLock(),
                      protocol_version_verified=verified)
            # Accepted firmware gets as far as the slot check.
            qc.get_setlist_position.return_value = None
            with self.subTest(device=device, firmware=firmware, verified=verified):
                with self.assertRaisesRegex(QCError, "active preset slot" if accepted
                                            else "Expected Quad Cortex Mini"):
                    set_wah_stop(qc, "LAB", 32, 1, 0)

    def test_tools_require_confirmation_and_return_errors(self):
        calls = ((server.set_wah_stop, ("LAB", 32, 1, 0)),
                 (server.set_split_balance_scenes, ("LAB", 32, 0, 0, list("AAABAAAB"))))
        for tool, args in calls:
            with self.subTest(tool=tool.__name__), patch.object(server, "_conn") as conn:
                self.assertIn("confirm", tool(*args)["error"])
                conn.assert_not_called()
                conn.return_value = Mock(device_type="QC", firmware="4.2.0")
                self.assertIn("Quad Cortex Mini", tool(*args, confirm=True)["error"])


if __name__ == "__main__":
    unittest.main()
