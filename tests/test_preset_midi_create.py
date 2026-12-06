"""Synthetic full-preset tests for creating MIDI Out messages."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from qc_mcp import protocol, server
from qc_mcp.preset_edit import _snapshot
from qc_mcp.preset_midi_create import BANK_DISABLED, create_message
from qc_mcp.preset_overlay import wire_revision
from qc_mcp.transport import QCError, QuadCortex
from test_preset_edit import SimulatedDevice


class MidiDevice(SimulatedDevice):
    _write_preset_midi_group = QuadCortex._write_preset_midi_group

    def __init__(self):
        super().__init__()
        preset = self.frame.preset
        for seq, size in ((preset.midi_messages, 12), (preset.midi_messages_general_v2, 120),
                          (preset.midi_messages_general, 10)):
            del seq[:]
            for _ in range(size):
                seq.add()
        sibling = preset.midi_messages_general_v2[4 * 12 + 3]
        sibling.type = 63
        sibling.MergeFromString(b"\xa0\x06\x09")
        self.raw = self.frame.SerializeToString()
        self.mirror = False

    def next_request_id(self):
        return 17

    def send(self, command, update):
        assert command == "MIDISettings" and update.action == protocol.ACTION["UPDATE"]
        self.calls.append(deepcopy(update))
        if self.failure == "before":
            raise OSError("send outcome unavailable")
        load = update.preset_load_messages.messages
        group = load[0] if load else update.general_midi_messages.messages[0]
        assert len(group.msg) == 12
        if load:
            slots = self.frame.preset.midi_messages
        else:
            start = group.source * 12
            slots = self.frame.preset.midi_messages_general_v2[start:start + 12]
            if self.mirror:
                self.frame.preset.midi_messages_general[group.source].CopyFrom(group.msg[0])
        for dest, msg in zip(slots, group.msg):
            dest.CopyFrom(msg)
        self.dirty = True
        if self.failure == "after":
            raise OSError("confirmation unavailable")
        if self.failure == "off-target":
            self.frame.preset.tempo = 100


class MidiCreationTests(unittest.TestCase):
    def setUp(self):
        self.qc = MidiDevice()
        self.cc = {"type": "CC", "channel": 2, "controller": 20, "value": 127}
        self.pc = {"type": "PC", "channel": 2, "program": 94}

    def baseline(self):
        return _snapshot(self.qc)[0], wire_revision(_snapshot(self.qc)[1])

    def preview(self, source, slot, message):
        return create_message(self.qc, source, slot, message, *self.baseline())

    def submit(self, preview, message, **kwargs):
        plan = preview["plan"]
        return create_message(self.qc, plan["source"], plan["slot"], message,
                              plan["identity"], plan["before_revision"],
                              plan_hash=preview["hash"], **kwargs)

    def test_create_channel_two_footswitch_cc_and_preserve_every_other_field(self):
        expected = deepcopy(self.qc.frame.preset)
        expected.midi_messages_general_v2[4 * 12 + 2].CopyFrom(
            type(expected.midi_messages[0])(type=1, channel=2, param1=20, param2=127, param3=127))
        preview = self.preview(4, 2, self.cc)
        self.assertEqual(preview["plan"]["wire"], dict(type=1, channel=2, param1=20, param2=127, param3=127))
        self.assertEqual(self.qc.calls, [])
        self.assertEqual(self.submit(preview, self.cc, confirm=True)["status"], "verified")
        self.assertEqual(self.qc.frame.preset, expected)
        packet, = self.qc.calls
        self.assertEqual(packet.general_midi_messages.messages[0].source, 4)
        self.assertEqual(len(packet.preset_load_messages.messages), 0)

    def test_preset_load_pc_uses_wire_program_and_disables_bank_select(self):
        preview = self.preview(-1, 0, self.pc)
        self.assertEqual(self.submit(preview, self.pc, confirm=True)["status"], "verified")
        packet, = self.qc.calls
        msg = packet.preset_load_messages.messages[0].msg[0]
        self.assertEqual((msg.channel, msg.param1, msg.param2, msg.param3),
                         (2, BANK_DISABLED, BANK_DISABLED, 94))
        self.assertEqual(len(packet.general_midi_messages.messages), 0)

    def test_first_slot_allows_only_the_exact_legacy_mirror(self):
        self.qc.mirror = True
        preview = self.preview(1, 0, self.pc)
        self.assertEqual(len(preview["plan"]["after_revisions"]), 2)
        self.assertEqual(self.submit(preview, self.pc, confirm=True)["status"], "verified")
        preset = self.qc.frame.preset
        self.assertEqual(preset.midi_messages_general[1], preset.midi_messages_general_v2[12])
        self.assertFalse(preset.midi_messages_general[0].ListFields())

    def test_refuses_opaque_empty_looking_slot_and_legacy_collision(self):
        preset = self.qc.frame.preset
        preset.midi_messages[1].MergeFromString(b"\xa0\x06\x09")
        preset.midi_messages_general[1].param3 = 94
        self.qc.raw = self.qc.frame.SerializeToString()
        with self.assertRaisesRegex(QCError, "opaque"):
            self.preview(-1, 1, self.pc)
        with self.assertRaisesRegex(QCError, "legacy"):
            self.preview(1, 0, self.pc)
        self.assertEqual(self.qc.calls, [])

    def test_rejects_bad_ranges_wrong_hash_and_changed_revision(self):
        for source, slot, message in ((8, 0, self.cc), (0, 12, self.pc),
                                      (0, 0, {**self.cc, "channel": 0}),
                                      (0, 0, {**self.pc, "program": 128})):
            with self.subTest(source=source, slot=slot, message=message), self.assertRaises(ValueError):
                self.preview(source, slot, message)
        preview = self.preview(0, 0, self.cc)
        with self.assertRaisesRegex(QCError, "hash"):
            self.submit({**preview, "hash": "wrong"}, self.cc, confirm=True)
        self.qc.frame.preset.tempo = 100
        self.qc.raw = self.qc.frame.SerializeToString()
        with self.assertRaisesRegex(QCError, "revision"):
            self.submit(preview, self.cc, confirm=True)
        self.assertEqual(self.qc.calls, [])

    def test_resume_read_only_and_confirmed_send_not_replayed(self):
        self.qc.failure = "after"
        preview = self.preview(7, 11, self.cc)
        pending = self.submit(preview, self.cc, confirm=True)
        self.assertEqual(pending["status"], "uncertain")
        result = self.submit(preview, self.cc, resume=pending["resume"])
        self.assertEqual(result["status"], "verified_by_resume_readback")
        with self.assertRaisesRegex(QCError, "revision"):
            self.submit(preview, self.cc, confirm=True)
        self.assertEqual(len(self.qc.calls), 1)

    def test_mcp_preview_and_resume_when_write_not_visible(self):
        identity, before = self.baseline()
        with patch.object(server, "_conn", return_value=self.qc):
            preview = server.create_preset_midi_out(0, 1, self.cc, identity, before)
            self.assertEqual(preview["status"], "preview")
        self.qc.failure = "before"
        pending = self.submit(preview, self.cc, confirm=True)
        with self.assertRaisesRegex(QCError, "does not establish"):
            self.submit(preview, self.cc, resume=pending["resume"])
        with self.assertRaisesRegex(QCError, "already attempted"):
            self.submit(preview, self.cc, confirm=True)
        self.assertEqual(len(self.qc.calls), 1)

    def test_refuses_off_target_audio_state_after_send(self):
        self.qc.failure = "off-target"
        preview = self.preview(-1, 0, self.cc)
        result = self.submit(preview, self.cc, confirm=True)
        self.assertEqual(result["status"], "uncertain")
        self.assertIn("Full preset readback", result["reason"])
        msg = self.qc.calls[0].preset_load_messages.messages[0].msg[0]
        self.assertEqual((msg.channel, msg.param1, msg.param2, msg.param3), (2, 20, 127, 127))
        with self.assertRaisesRegex(QCError, "does not establish"):
            self.submit(preview, self.cc, resume=result["resume"])
        self.assertEqual(len(self.qc.calls), 1)

    def test_delete_footswitch_pc_requires_cleared_mirror(self):
        self.qc.mirror = True
        preview = self.preview(4, 0, self.pc)
        self.submit(preview, self.pc, confirm=True)
        preview = self.preview(4, 0, None)
        self.assertEqual(preview["plan"]["previous"]["param3"], 94)
        self.assertEqual(self.submit(preview, None, confirm=True)["status"], "verified")
        self.assertFalse(self.qc.frame.preset.midi_messages_general_v2[48].ListFields())
        self.assertFalse(self.qc.frame.preset.midi_messages_general[4].ListFields())
        self.assertEqual(self.qc.frame.preset.midi_messages_general_v2[51].type, 63)

    def test_legacy_mirror_left_behind_is_uncertain(self):
        self.qc.mirror = True
        self.submit(self.preview(4, 0, self.pc), self.pc, confirm=True)
        self.qc.mirror = False
        preview = self.preview(4, 0, None)
        pending = self.submit(preview, None, confirm=True)
        self.assertEqual(pending["status"], "uncertain")
        with self.assertRaisesRegex(QCError, "does not establish"):
            self.submit(preview, None, resume=pending["resume"])

    def test_delete_one_preset_load_slot_and_refuse_opaque(self):
        self.submit(self.preview(-1, 0, self.cc), self.cc, confirm=True)
        self.submit(self.preview(-1, 1, self.pc), self.pc, confirm=True)
        identity, before = self.baseline()
        with patch.object(server, "_conn", return_value=self.qc):
            preview = server.delete_preset_midi_out(-1, 0, identity, before)
            result = server.delete_preset_midi_out(
                -1, 0, identity, before, confirm=True, plan_hash=preview["hash"])
        self.assertEqual(result["status"], "verified")
        self.assertFalse(self.qc.frame.preset.midi_messages[0].ListFields())
        self.assertEqual(self.qc.frame.preset.midi_messages[1].param3, 94)
        with self.assertRaisesRegex(QCError, "opaque"):
            self.preview(4, 3, None)


if __name__ == "__main__":
    unittest.main()
