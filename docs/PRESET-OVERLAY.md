# Catalog-backed preset overlays

The overlay module builds an editable JSON document from a parsed preset and a
list of selected grid coordinates and parameter indexes. Each entry contains
the model, parameter label, unit, display range and value. Scene entries use
zero-based indexes from 0 to 7. A fixed parameter uses a null scene index.

Call `editable(preset, selectors)` to create the document, then change only
the values and call `plan_edits(preset, active_scene, baseline, edited)`.
The result contains the proposed changes, a plan checksum and an in-memory
Protobuf with only the selected values modified. The module checks the full
baseline revision, catalog ranges and the active scene before planning.
Parameters controlled by expression pedals and ambiguous coordinates are
rejected.

The optional controlled-language form uses one line per parameter.
For example, select the Compressor model and enter these catalog names.

```text
Cory Wong The 4th Position Compressor / VOLUME = 55 % [fixe]
Cory Wong The 4th Position Compressor / COMPRESSION = 35 % [scène A]
```

The planner keeps routing, bypass, unedited scene values, opaque MIDI and
unknown Protobuf fields from the supplied baseline. Keep the original file
archive alongside the editable document. An overlay is a scoped plan, and
its compiled message is an offline projection. This module has no device
writer or hardware restore entry point.
