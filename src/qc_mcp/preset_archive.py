"""Lossless file-only archives for captured Quad Cortex preset protobufs."""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import tempfile

from google.protobuf.message import DecodeError

from . import protocol

FORMATS = ("BinaryPreset", "RecallPreset")
GENERATIONS = protocol.PROTOCOL_VERSIONS
MAX_PAYLOAD = 8 * 1024 * 1024
MAX_ARCHIVE = 4 * ((MAX_PAYLOAD + 2) // 3) + 1024
ARCHIVE_KEYS = {"version", "format", "generation", "encoding", "sha256", "data"}


def _validate_payload(data: bytes, generation: str, wire_format: str) -> None:
    if generation not in GENERATIONS or wire_format not in FORMATS:
        raise ValueError("Unsupported preset generation or wire format")
    if not 0 < len(data) <= MAX_PAYLOAD:
        raise ValueError("Preset payload is empty or too large")
    recall = protocol.message_class("RecallPreset", generation)()
    try:
        if wire_format == "RecallPreset":
            recall.ParseFromString(data)
            if not recall.HasField("preset"):
                raise ValueError("RecallPreset has no BinaryPreset")
            preset = recall.preset
        else:
            preset = type(recall.preset).FromString(data)
    except DecodeError as exc:
        raise ValueError("Invalid preset protobuf") from exc
    if not preset.chains:
        raise ValueError("Preset payload has no chains")


def archive_preset(data: bytes, *, generation: str, wire_format: str) -> dict:
    """Validate a captured payload and retain its original bytes in a JSON envelope."""
    _validate_payload(data, generation, wire_format)
    return {
        "version": 1,
        "format": wire_format,
        "generation": generation,
        "encoding": "base64",
        "sha256": hashlib.sha256(data).hexdigest(),
        "data": base64.b64encode(data).decode("ascii"),
    }


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate archive key: {key}")
        result[key] = value
    return result


def decode_archive(text: bytes) -> tuple[dict, bytes]:
    """Decode and validate the envelope without reserializing the preset payload."""
    if len(text) > MAX_ARCHIVE:
        raise ValueError("Preset archive is too large")
    try:
        envelope = json.loads(text, object_pairs_hook=_unique_pairs)
    except (UnicodeDecodeError, RecursionError) as exc:
        raise ValueError("Invalid preset archive JSON") from exc
    if (not isinstance(envelope, dict) or set(envelope) != ARCHIVE_KEYS
            or type(envelope["version"]) is not int or envelope["version"] != 1
            or envelope["encoding"] != "base64" or not isinstance(envelope["data"], str)):
        raise ValueError("Unsupported or malformed preset archive")
    try:
        data = base64.b64decode(envelope["data"], validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid archive base64") from exc
    if base64.b64encode(data).decode("ascii") != envelope["data"]:
        raise ValueError("Archive base64 is not canonical")
    if envelope["sha256"] != hashlib.sha256(data).hexdigest():
        raise ValueError("Preset archive checksum mismatch")
    _validate_payload(data, envelope["generation"], envelope["format"])
    return envelope, data


def _read_bounded(path: Path, limit: int) -> bytes:
    with path.open("rb") as source:
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Input file is too large")
    return data


def _write_new(path: Path, data: bytes) -> None:
    """Publish a complete file atomically and fail if its destination exists."""
    with tempfile.TemporaryDirectory(prefix=".qc-archive-", dir=path.parent) as temp:
        staged = Path(temp) / "output"
        fd = os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(staged, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("export", "inspect", "import"):
        command = commands.add_parser(name)
        command.add_argument("source", type=Path)
        if name != "inspect":
            command.add_argument("destination", type=Path)
            command.add_argument("--generation", choices=GENERATIONS, required=True)
            command.add_argument("--format", dest="wire_format", choices=FORMATS, required=True)
        if name == "import":
            command.add_argument("--expect-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "export":
            envelope = archive_preset(_read_bounded(args.source, MAX_PAYLOAD),
                                      generation=args.generation, wire_format=args.wire_format)
            _write_new(args.destination, (json.dumps(envelope, indent=2) + "\n").encode())
        else:
            envelope, data = decode_archive(_read_bounded(args.source, MAX_ARCHIVE))
            if args.command == "inspect":
                print(json.dumps({key: value for key, value in envelope.items() if key != "data"}))
            else:
                if (envelope["sha256"], envelope["generation"], envelope["format"]) != (
                        args.expect_sha256, args.generation, args.wire_format):
                    raise ValueError("Archive differs from the expected checksum, generation or format")
                _write_new(args.destination, data)
    except FileExistsError:
        parser.exit(2, "error: destination exists; choose a new path\n")
    except (OSError, ValueError) as exc:
        parser.exit(2, f"error: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
