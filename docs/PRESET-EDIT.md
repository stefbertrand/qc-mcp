# Direct preset export and guarded JSON editing

Use the MCP tool `export_preset_for_edit` on a clean active preset in a
local user setlist. Pass parameter selectors as zero-based
`[row, column, parameter index]` triples. The response includes the slot
identity, active scene, raw correlated RecallPreset protobuf archive, and a
versioned catalog-based editable document. Keep the export unchanged and copy
its `document` for editing. Archive bytes can contain preset names and other
user data. Keep archives outside shared source control.

1. Edit the values in the copy, keeping the declared units, selectors and scene
   indices. The overlay supports catalogued float parameters without an EXP
   assignment, in fixed mode or in the currently active scene.
2. Call `apply_preset_json_edit` with the original response as `exported`, the
   modified document as `edited`, and the exported `identity` as `destination`.
   The default call runs offline. Review the returned `plan.diff` and
   `plan.hash`.
3. With the same clean destination and scene still active, repeat the call with
   `confirm: true`, `allow_working_edit: true` and `plan_hash` set to the
   reviewed hash. Write access requires a verified Quad Cortex Mini on CorOS
   4.1.1 or 4.2, on the same generation as the export. Export again after a
   firmware update. Keep concurrent desktop, pedal and controller
   edits paused for the duration. The client lock serializes its own commands.
4. Each parameter is sent individually. The tool compares the entire parsed
   preset against the expected protobuf revision after each write. This covers
   the untouched scenes, MIDI, EXP links and protobuf unknown fields. Check
   the returned status and journal. The edited working preset stays unsaved.

If the result is `uncertain`, keep the original export, edited document,
reviewed plan hash and returned resume token. Repeat the confirmed call with
that token as `resume`. The executor only advances when fresh readback proves
the entire expected state after that operation. It skips that operation and
starts with the next one. An unchanged or divergent revision stops the run.
Inspect the working state before taking further action.

On 4.2, turning a footswitch that sends CC Relative stores its last value in the
preset. That changes the revision, so the edit is refused or stops. Reload the
preset and export again.

On a Quad Cortex Mini with CorOS 4.1.1, a fixed value and an active-scene value
were edited in one plan, and a fixed edit was saved and recalled. On CorOS 4.2.0
the same kind of plan was applied, verified and reloaded without saving. The
first edit of a preset saved on an older CorOS restamps `modified_version` and
`oldest_compatible_version`. The revision ignores those two fields.

The tools leave setlist navigation, saving and recall to the operator.
Cross-slot copy, full archive restore to hardware, block placement, routing,
renaming, and MIDI or EXP edits are outside this workflow. The archive
preserves the original wire bytes; the revision check uses deterministic
serialization of the parsed preset, excluding the request envelope.
