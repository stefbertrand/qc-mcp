# Codex preset workflow

Use this workflow for a small catalog-resolved tone with a verified device
destination. The included recipe resolves a bounded description. An example
request is “Build a vocal, filtered echo for sparse clean arpeggios. Use a
fixed wah near 42%, suppress the echo below 220 Hz, and keep mix and feedback
at 18% and 24%.” Codex can translate this to the explicit, reproducible form:

    Glass verse. Fixed wah 42 %, echo high-pass 220 Hz, mix 18 %, feedback 24 %.

1. Compile the explicit description with `qc_mcp.sound_recipe.glass_verse`.
   Inspect the resolved devices, parameter units, values and grid cells.
2. Use a builder that supports the compiled declaration on the target
   firmware. Select an authorized destination, record its identity and initial
   revision, verify a clean blank grid, and check placement and routing
   feasibility. Verify every write by readback and stop on a mismatch.
3. Save using the builder's established save path. Recheck the catalog, read
   back the preset independently, then recall it and compare its full content
   while accounting for metadata the device generates on save. This confirms
   structural conformance. Listening is a separate check.
4. Use `export_preset_for_edit` on the recalled preset. Inspect the catalog
   parameter indices in the recipe result before passing selectors. Save the
   archive separately and copy the editable document.
5. For a follow-up such as “Make the fixed wah slightly brighter, at 46%,”
   update the corresponding value in the JSON document. Call
   `apply_preset_json_edit` for the offline diff, then pass the reviewed hash
   and explicit working-edit permission. Verify the journal before saving
   and repeating the independent readback and recall checks.

The contribution provides the catalog recipe, raw export, offline diff and
verified working-copy edits. This example requires a separately connected
guarded builder for grid creation, and an established save and recall path.
See [the device edit guide](PRESET-EDIT.md) for the qualified write profile
and checkpoint handling.
