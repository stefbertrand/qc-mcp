# Offline preset archives

The preset archive command packages a previously captured BinaryPreset or
RecallPreset protobuf as versioned JSON. It restores the original bytes to a new
local file. It requires no device session and has no path that writes to a Quad
Cortex.

## Export and inspect

Supply the CorOS descriptor generation and the original protobuf message format.

```sh
python -m qc_mcp.preset_archive export captured.pb preset.json \
  --generation 4.1 --format RecallPreset
python -m qc_mcp.preset_archive inspect preset.json
```

The envelope includes the format, generation, SHA-256 and base64 payload.
Inspection validates the archive and displays the metadata without printing the
preset bytes. Keep the payload checksum with a trusted inventory if the archive
will be moved or handed off. Archives can contain preset names, author metadata
and MIDI configuration.

## Restore to a new file

```sh
python -m qc_mcp.preset_archive import preset.json restored.pb \
  --generation 4.1 --format RecallPreset --expect-sha256 "$EXPECTED_SHA256"
```

Set `EXPECTED_SHA256` to the recorded checksum and use the generation and
format for the intended payload.
Generations 4.0, 4.1 and 4.2 are supported. The command preserves unknown
protobuf fields and opaque MIDI bytes by retaining the original payload.
It preserves the original message wrapper too.

Import stops if the expected metadata differs or the output path already exists.
It publishes a complete file using a hard link on the destination filesystem.
If that filesystem does not support hard links, choose a new path on one that
does. A failed operation leaves an existing output intact, so it can be retried
with a new path. This workflow verifies local files. Device restoration and
cross-generation conversion require separate validation.
