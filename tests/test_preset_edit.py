"""Device edit contract exercised with synthetic presets and no hardware."""
from collections import deque
from copy import deepcopy
from threading import RLock
import unittest
from unittest.mock import patch

from qc_mcp import preset_edit, protocol, server
from qc_mcp.preset_archive import decode_archive
from qc_mcp.preset_edit import apply_preset_edit, export_preset_edit, prepare_preset_edit
from qc_mcp.preset_overlay import parameter_at, without_version_stamps
from qc_mcp.transport import QCError, QuadCortex
import json


class SimulatedDevice:
    protocol_version_verified = True
    device_type = "ATMA"

    def __init__(self, firmware="4.1.1", model_hash=5024):
        self.firmware = firmware
        self.protocol_version = protocol.generation(firmware)
        self._io_lock = RLock()
        self.frame = protocol.message_class("RecallPreset", self.protocol_version)()
        self.frame.preset.name = "Synthetic device edit"
        model = self.frame.preset.chains.add(row=0).models.add(column=1, hash=model_hash)
        for row in range(1, 4):
            self.frame.preset.chains.add(row=row)
        scene = model.params.add(index=0, scene_mode=True)
        fixed = model.params.add(index=3, scene_mode=False)
        exp = model.params.add(index=1, expression=1, expression_min=0.25, expression_max=0.75)
        for index in range(8):
            scene.param_values.add(float_value=index / 10)
            fixed.param_values.add(float_value=0.5)
            exp.param_values.add(float_value=0.5)
        preset = self.frame.preset
        preset.midi_messages.add(type=63, channel=2, param1=7, param2=0, param3=127)
        preset.ParseFromString(preset.SerializeToString() + b"\xa0\x06\x09")
        self.raw = self.frame.SerializeToString() + b"\xa0\x06\x07"
        self.pointer = dict(folder_key="synthetic", position=4, is_factory=False,
                            is_downloads=False, downloads_key="", is_plugin=False, plugin_key="")
        self.scene = 0
        self.dirty = False
        self.calls = []
        self.failure = None
        self.dirty_lag = 0

    def require_setlist_position(self):
        return dict(self.pointer)

    def get_current_preset_with_wire(self):
        raw = self.frame.SerializeToString() if self.dirty else self.raw
        return type(self.frame).FromString(raw).preset, raw

    def read_state(self, name, *, strict):
        assert strict
        cls = protocol.message_class(name, self.protocol_version)
        if name == "PresetDirty" and self.dirty and self.dirty_lag:
            self.dirty_lag -= 1
            return cls(is_dirty=False)
        return cls(selected_scene=self.scene) if name == "Scene" else cls(is_dirty=self.dirty)

    def _write(self, row, column, index, value, scene):
        self.calls.append(index)
        if self.failure == "before":
            raise OSError("send outcome unavailable")
        _, parameter = parameter_at(self.frame.preset, row, column, index)
        values = parameter.param_values
        for offset in range(len(values)) if scene is None else [scene]:
            values[offset].float_value = value
        self.dirty = True
        for field in ("modified_version", "oldest_compatible_version"):
            self.frame.preset.ClearField(field)
            getattr(self.frame.preset, field).append(self.firmware)
        if self.failure == "after":
            raise OSError("confirmation unavailable")
        if self.failure == "off-target":
            self.frame.preset.midi_messages[0].param3 = 0

    def set_param_typed(self, row, column, index, values, *, scene_mode):
        assert scene_mode is False
        self._write(row, column, index, values[0][0], None)

    def _write_active_scene_param(self, row, column, index, value):
        self._write(row, column, index, value, self.scene)


class DeviceEditTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(protocol.set_version, protocol.active_version())
        self.load(SimulatedDevice())

    def load(self, qc):
        self.qc = qc
        protocol.set_version(qc.firmware)
        self.exported = export_preset_edit(self.qc, [[0, 1, 3], [0, 1, 0]])
        self.destination = self.exported["identity"]
        self.edited = deepcopy(self.exported["document"])
        self.edited["parameters"][0]["value"] = self.edited["parameters"][0]["maximum"] * 0.55
        self.edited["parameters"][1]["value"] = self.edited["parameters"][1]["maximum"] * 0.35
        self.plan = prepare_preset_edit(self.exported, self.edited, self.destination)

    def apply(self, **overrides):
        options = dict(expected_hash=self.plan["hash"], allow_working_edit=True)
        return apply_preset_edit(self.qc, self.exported, self.edited, self.destination,
                                 **{**options, **overrides})

    def test_exact_raw_export_and_offline_preview(self):
        _, raw = decode_archive(json.dumps(self.exported["archive"]).encode())
        self.assertEqual(raw, self.qc.raw)
        with patch.object(server, "_conn", side_effect=AssertionError("device access")):
            result = server.apply_preset_json_edit(self.exported, self.edited, self.destination)
            self.assertEqual(result["status"], "preview")
            self.assertEqual(result["plan"], self.plan)
            refused = server.apply_preset_json_edit(self.exported, self.edited,
                                                     self.destination, confirm=True)
            self.assertIn("error", refused)
        self.assertEqual(self.qc.calls, [])
        self.assertEqual(len(result["plan"]["diff"]), 2)

    def test_explicit_permission_hash_and_firmware(self):
        with self.assertRaisesRegex(QCError, "permission"):
            self.apply(allow_working_edit=False)
        with self.assertRaisesRegex(QCError, "hash"):
            self.apply(expected_hash="wrong")
        self.qc.firmware = "4.1.2"
        with self.assertRaisesRegex(QCError, "4.1.1"):
            self.apply()
        self.assertEqual(self.qc.calls, [])

    def test_mini_on_42_is_supported_and_other_units_are_refused(self):
        self.load(SimulatedDevice("4.2.0"))
        self.assertEqual(self.plan["generation"], "4.2")
        for field, value in (("device_type", "QC"), ("protocol_version_verified", False),
                             ("firmware", "4.3.0")):
            with self.subTest(field=field), patch.object(self.qc, field, value), \
                    self.assertRaisesRegex(QCError, "requires a verified"):
                self.apply()
        self.assertEqual(self.qc.calls, [])
        self.assertEqual(self.apply()["status"], "verified")
        self.assertEqual(self.qc.calls, [3, 0])

    def test_export_from_an_older_generation_previews_but_does_not_apply(self):
        # Model 50 was renamed in the 4.2 catalog.
        self.load(SimulatedDevice(model_hash=50))
        protocol.set_version("4.2.0")
        self.assertEqual(prepare_preset_edit(self.exported, self.edited, self.destination), self.plan)
        self.qc = SimulatedDevice("4.2.0", model_hash=50)
        with self.assertRaisesRegex(QCError, "Export the preset again"):
            self.apply()
        self.assertEqual(self.qc.calls, [])

    def test_wrong_identity_scene_dirty_or_revision(self):
        with self.assertRaisesRegex(ValueError, "Destination"):
            prepare_preset_edit(self.exported, self.edited, {**self.destination, "position": 5})
        for name, value in (("pointer", {**self.qc.pointer, "position": 5}),
                            ("scene", 1), ("dirty", True),
                            ("raw", self.qc.raw.replace(b"\xa0\x06\x09", b"\xa0\x06\x08"))):
            with self.subTest(field=name), patch.object(self.qc, name, value):
                with self.assertRaisesRegex(QCError, "checkpoint"):
                    self.apply()
        self.assertEqual(self.qc.calls, [])

    def test_verified_edit_preserves_remaining_scene_values_and_opaque_fields(self):
        expected = deepcopy(self.qc.frame.preset)
        _, fixed = parameter_at(expected, 0, 1, 3)
        _, scene = parameter_at(expected, 0, 1, 0)
        for value in fixed.param_values:
            value.float_value = 0.55
        scene.param_values[0].float_value = 0.35
        result = self.apply()
        self.assertEqual(result["status"], "verified")
        self.assertFalse(result["saved"])
        self.assertEqual(without_version_stamps(self.qc.frame.preset), expected)
        self.assertEqual(self.qc.calls, [3, 0])

    def test_dirty_flag_that_lags_the_readback_is_awaited(self):
        self.qc.dirty_lag = 2
        self.assertEqual(self.apply()["status"], "verified")
        self.assertEqual(self.qc.calls, [3, 0])

    def test_dirty_flag_that_never_rises_is_uncertain(self):
        self.qc.dirty_lag = 10_000
        with patch.object(preset_edit, "DIRTY_SETTLE_S", 0.2):
            self.assertEqual(self.apply()["status"], "uncertain")
        self.assertEqual(self.qc.calls, [3])

    def test_lost_confirmation_resumes_without_duplicate_send(self):
        self.qc.failure = "after"
        pending = self.apply()
        self.assertEqual(pending["status"], "uncertain")
        self.qc.failure = None
        resumed = self.apply(resume=pending["resume"])
        self.assertEqual(resumed["status"], "verified")
        self.assertEqual(resumed["journal"][0]["status"], "verified_by_resume_readback")
        self.assertEqual(self.qc.calls, [3, 0])
        with self.assertRaisesRegex(QCError, "checkpoint"):
            self.apply(resume=pending["resume"])
        self.assertEqual(self.qc.calls, [3, 0])

    def test_unchanged_or_divergent_readback_stops_without_resend(self):
        for failure in ("before", "off-target"):
            with self.subTest(failure=failure):
                self.qc = SimulatedDevice()
                self.qc.failure = failure
                pending = self.apply()
                self.assertEqual(pending["status"], "uncertain")
                with self.assertRaisesRegex(QCError, "checkpoint"):
                    self.apply(resume=pending["resume"])
                self.assertEqual(self.qc.calls, [3])

    def test_transport_returns_only_matching_original_payload(self):
        device = QuadCortex.__new__(QuadCortex)
        device._io_lock = RLock()
        model = type(self.qc.frame)
        frame = model.FromString(self.qc.raw)
        frame.request_id = 17
        exact = frame.SerializeToString()
        stale = model.FromString(exact)
        stale.request_id = 16
        command = protocol.NAME_TO_CMD["RecallPreset"]
        device._pending = deque([(command, stale, b"", stale.SerializeToString()),
                                 (command, frame, b"", exact)])
        device._collect = lambda timeout: None
        device.next_request_id = lambda: 17
        with patch.object(device, "send") as send, patch.object(protocol, "message_class", return_value=model):
            parsed, raw = device.get_current_preset_with_wire()
            self.assertEqual(send.call_args.args[1].request_id, 17)
        self.assertEqual(parsed, frame.preset)
        self.assertEqual(raw, exact)
        self.assertEqual(len(device._pending), 1)


if __name__ == "__main__":
    unittest.main()
