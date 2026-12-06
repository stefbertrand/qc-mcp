# Create a Preset MIDI Out message with MCP

`get_preset_midi_out()` returns the preset name, slot identity, full
`preset_revision` and raw MIDI slots. Use `preset_position` plus the
`preset_name` under the key `name` as `preset_identity`.

```text
create_preset_midi_out(
    source: int, slot: int, message: dict, preset_identity: dict,
    expected_revision: str, confirm: bool = False, plan_hash: str = "",
    resume: dict | None = None,
) -> dict
```

Source `-1` is preset load. Sources `0` through `7` are footswitches A–H;
slot indices are `0` through `11` within each source. A source number
describes the stored group; what a switch triggers depends on the active
device mode and assignments.

Supply either `{"type":"PC","channel":2,"program":94}` or
`{"type":"CC","channel":2,"controller":20,"value":127}`, for example.
Channels are 1–16 and the program, controller and value are MIDI data bytes
in 0–127. Program 94 uses wire byte 94. PC uses disabled bank selectors.
Fixed CC stores the value in both value fields to cover the firmware's
observed footswitch encoding.

1. Preview with the identity and full revision from the MIDI read.
2. Review the source, slot and raw message. Repeat with `confirm: true`
   and the returned `hash` as `plan_hash`.
3. Check `status` for `verified`. The tool applies one MIDISettings packet
   for the target group, requires a complete readback, and leaves the preset
   unsaved. Save or recall separately when appropriate.

If a send or readback is uncertain, repeat the same request with the returned
`resume` and the reviewed `plan_hash`. When the response itself was lost,
the earlier preview's `plan` can be passed as `{"plan": ...}`. This only
reads the preset. It reports success if the full revision is an allowed
post-write projection. On unchanged or divergent state, inspect the device.
The live client refuses to dispatch the same reviewed plan twice. Retain the
preview across restarts and use readback-only resume after uncertainty.

Creation requires a verified Quad Cortex Mini on CorOS 4.1.1 and the complete
12-slot preset-load and 120-slot general MIDI layout. It works on a generated
working preset before saving if the device exposes that layout and the local
slot can be identified. Entirely empty messages can be populated. Slots with
opaque data, even when their decoded type is zero, are refused. For first-slot
footswitch creation, the matching legacy entry must also be empty. Readback
accepts the exact legacy mirror when the firmware creates it. Other MIDI
slots, audio, EXP assignments and opaque fields must all match the projection.

Replacement, Bank Select, expression sources and CC toggles are
outside this API. Preview and creation do not recall the preset or measure
the physical MIDI received by an external device.

## Delete one message

`delete_preset_midi_out(source, slot, preset_identity, expected_revision,
confirm=False, plan_hash="", resume=None)` uses the same preview and
readback-only recovery. The preview shows the previous raw message. The tool
accepts one PC with disabled bank selectors or one fixed CC with matching
value fields and refuses opaque messages. It leaves holes in the group and
preserves the other eleven slot indices. When deleting a first-slot switch
message, an existing matching legacy mirror must also clear. A leftover
mirror produces an uncertain result and never triggers a second write.

The deletion workflow has been tested on a simulated transport.
