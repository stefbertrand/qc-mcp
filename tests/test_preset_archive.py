"""Synthetic file round-trips, including protobuf fields unknown to qc-mcp."""
import base64
from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from qc_mcp import protocol
from qc_mcp.preset_archive import archive_preset, decode_archive, main


def synthetic(generation):
    packet = protocol.message_class("RecallPreset", generation)()
    preset = packet.preset
    preset.name = "Synthetic preset"
    preset.default_scene = 3
    preset.volume = 0.75
    preset.scene_labels.extend(["CLEAN", "LEAD"])
    chain = preset.chains.add(row=0, in_portid=1, out_portid=6)
    model = chain.models.add(column=0, hash=1)
    param = model.params.add(index=0, scene_mode=True, expression=1,
                             expression_min=0.25, expression_max=0.75)
    for value in (0.25, 0.5, 0.75):
        param.param_values.add(float_value=value)
    preset.bypass.add(row=0).colBypass.add(column=0, sceneMode=True).sceneBypass.add(bypass=True)
    preset.midi_messages.add(type=3, channel=2, param1=4294967295, param2=0, param3=94)
    preset.midi_messages_general_v2.add(type=63, channel=2, param1=7, param2=0, param3=127)
    # Unknown field 100, wire type varint, value 9, embedded inside the preset.
    payload = preset.SerializeToString() + b"\xa0\x06\x09"
    preset.ParseFromString(payload)
    return payload, packet.SerializeToString()


class PresetArchiveTests(unittest.TestCase):
    def test_roundtrip_is_byte_exact_for_both_schemas_and_formats(self):
        for generation in protocol.PROTOCOL_VERSIONS:
            for wire_format, sample in zip(("BinaryPreset", "RecallPreset"), synthetic(generation)):
                with self.subTest(generation=generation, wire_format=wire_format):
                    exported = archive_preset(sample, generation=generation, wire_format=wire_format)
                    envelope, data = decode_archive(json.dumps(exported).encode())
                    self.assertEqual(envelope, exported)
                    self.assertEqual(data, sample)
                    wrapper = protocol.message_class("RecallPreset", generation)
                    preset = (wrapper.FromString(data).preset if wire_format == "RecallPreset"
                              else type(wrapper().preset).FromString(data))
                    self.assertEqual(preset.default_scene, 3)
                    self.assertEqual(preset.chains[0].out_portid, 6)
                    self.assertEqual(preset.chains[0].models[0].params[0].expression_max, 0.75)
                    self.assertTrue(preset.bypass[0].colBypass[0].sceneBypass[0].bypass)
                    self.assertEqual(preset.midi_messages[0].param2, 0)
                    self.assertEqual(preset.midi_messages_general_v2[0].type, 63)
                    known = type(preset)()
                    known.CopyFrom(preset)
                    known.DiscardUnknownFields()
                    self.assertNotEqual(preset, known)

    def test_corrupt_malformed_or_wrong_wire_inputs_are_rejected(self):
        sample, _ = synthetic("4.1")
        envelope = archive_preset(sample, generation="4.1", wire_format="BinaryPreset")
        for changed in ({"sha256": "0"*64}, {"data": "!"}, {"version": True}, {"generation": "9.0"},
                        {"unexpected": True}, {"format": "RecallPreset"}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                decode_archive(json.dumps(envelope | changed).encode())
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            decode_archive(b'{"version":1,"version":2}')
        corrupt = b"\xff"
        with self.assertRaisesRegex(ValueError, "Invalid preset protobuf"):
            decode_archive(json.dumps(envelope | {
                "data": base64.b64encode(corrupt).decode(),
                "sha256": hashlib.sha256(corrupt).hexdigest(),
            }).encode())

    def test_cli_guards_and_recovers_without_touching_existing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, archive, restored = (root / name for name in ("source.pb", "archive.json", "restored.pb"))
            payload, _ = synthetic("4.1")
            source.write_bytes(payload)
            flags = ["--generation", "4.1", "--format", "BinaryPreset"]
            self.assertEqual(main(["export", str(source), str(archive), *flags]), 0)
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["inspect", str(archive)]), 0)
            metadata = json.loads(output.getvalue())
            self.assertNotIn("data", metadata)
            args = ["import", str(archive), str(restored), *flags]
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(args + ["--expect-sha256", "0"*64])
            self.assertFalse(restored.exists())
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main([*args, "--generation", "4.0", "--expect-sha256", metadata["sha256"]])
            self.assertFalse(restored.exists())
            args += ["--expect-sha256", metadata["sha256"]]
            with patch("qc_mcp.preset_archive.os.link", side_effect=OSError("interrupted")), \
                    redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(args)
            self.assertFalse(restored.exists())
            self.assertFalse(list(root.glob(".qc-archive-*")))
            self.assertEqual(main(args), 0)
            self.assertEqual(restored.read_bytes(), payload)
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(args)
            self.assertEqual(restored.read_bytes(), payload)
            self.assertEqual(source.read_bytes(), payload)

    def test_bounds_and_empty_payload(self):
        sample, _ = synthetic("4.1")
        flags = {"generation": "4.1", "wire_format": "BinaryPreset"}
        with self.assertRaisesRegex(ValueError, "empty"):
            archive_preset(b"", **flags)
        with patch("qc_mcp.preset_archive.MAX_PAYLOAD", 1), self.assertRaisesRegex(ValueError, "too large"):
            archive_preset(sample, **flags)
        envelope = json.dumps(archive_preset(sample, **flags)).encode()
        with patch("qc_mcp.preset_archive.MAX_ARCHIVE", 1), self.assertRaisesRegex(ValueError, "too large"):
            decode_archive(envelope)


if __name__ == "__main__":
    unittest.main()
