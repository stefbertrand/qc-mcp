"""Correlated preset export and guarded application of a JSON parameter overlay."""
from __future__ import annotations

import json
import time

from . import catalog, protocol
from .backend import BridgeError
from .preset_archive import archive_preset, decode_archive
from .preset_overlay import editable, plan_edits, revision, wire_revision
from .transport import QCError


def _require_write_profile(qc, generation):
    """Writes are limited to the Mini on CorOS 4.1.1 or 4.2, on the exported schema."""
    version = protocol.parse_version(qc.firmware)
    if (qc.device_type != "ATMA" or not qc.protocol_version_verified
            or not (version == (4, 1, 1) or version[:2] == (4, 2))):
        raise QCError("Applying JSON edits requires a verified Quad Cortex Mini on CorOS 4.1.1 or 4.2")
    if generation != qc.protocol_version:
        raise QCError(f"This export is from CorOS {generation} and the device runs "
                      f"{qc.protocol_version}. Export the preset again.")


def _snapshot(qc, *, wire=False):
    """The caller holds the client I/O lock over observation and any write."""
    if not qc.protocol_version_verified:
        raise QCError("Device protocol generation is not verified")
    pointer = qc.require_setlist_position()
    if (pointer["is_factory"] or pointer["is_plugin"] or pointer["is_downloads"]
            or type(pointer["position"]) is not int):
        raise QCError("Preset editing requires a local user slot")
    result = qc.get_current_preset_with_wire()
    if result is None:
        raise QCError("No correlated preset response")
    preset, raw = result
    scene = qc.read_state("Scene", strict=True)
    dirty = qc.read_state("PresetDirty", strict=True)
    if (scene is None or not scene.HasField("selected_scene") or not 0 <= scene.selected_scene < 8
            or dirty is None
            or pointer != qc.require_setlist_position()):
        raise QCError("Could not establish a stable preset identity, scene and dirty state")
    identity = {**pointer, "name": preset.name}
    return identity, preset, scene.selected_scene, dirty.is_dirty, raw if wire else None


def export_preset_edit(qc, selectors):
    """Read the active clean preset and preserve its correlated wire payload."""
    with qc._io_lock:
        identity, preset, scene, dirty, raw = _snapshot(qc, wire=True)
        if dirty:
            raise QCError("Export requires a clean preset")
        archive = archive_preset(raw, generation=qc.protocol_version, wire_format="RecallPreset")
        return {"identity": identity, "scene": scene, "archive": archive,
                "document": editable(preset, selectors)}


def prepare_preset_edit(exported, edited, destination):
    """Recompile the selected overlay from archived bytes without any device access."""
    if (destination != exported["identity"] or not destination.get("folder_key")
            or type(destination.get("position")) is not int or not 0 <= destination["position"] < 256
            or any(destination.get(key) for key in ("is_factory", "is_plugin", "is_downloads"))
            or not isinstance(destination.get("name"), str)):
        raise ValueError("Destination must match the exported local slot identity")
    envelope, raw = decode_archive(json.dumps(exported["archive"]).encode())
    if envelope["format"] != "RecallPreset" or type(exported["scene"]) is not int or not 0 <= exported["scene"] < 8:
        raise ValueError("Expected a direct export with a valid active scene")
    preset = protocol.message_class("RecallPreset", envelope["generation"]).FromString(raw).preset
    if preset.name != destination["name"]:
        raise ValueError("The archive preset name differs from the destination identity")
    with catalog.for_generation(envelope["generation"]):
        overlay, _ = plan_edits(preset, exported["scene"], exported["document"], edited)
    plan = {"destination": destination, "scene": exported["scene"],
            "generation": envelope["generation"], "source_sha256": envelope["sha256"],
            "baseline_revision": wire_revision(preset), "operations": overlay["operations"],
            "diff": overlay["diff"], "saves": False}
    return {**plan, "hash": revision(plan)}


# The device raises PresetDirty shortly after the edit is already readable.
DIRTY_SETTLE_S = 2.0


def _observe(qc, plan, expected_revision, *, dirty):
    deadline = time.monotonic() + DIRTY_SETTLE_S
    identity, preset, scene, modified, _ = _snapshot(qc)
    while dirty and not modified and time.monotonic() < deadline:
        time.sleep(0.1)
        identity, preset, scene, modified, _ = _snapshot(qc)
    if (identity != plan["destination"] or scene != plan["scene"] or modified is not dirty
            or wire_revision(preset) != expected_revision):
        raise QCError("Active identity, revision, scene or dirty state differs from the checkpoint")


def apply_preset_edit(qc, exported, edited, destination, *, expected_hash,
                      allow_working_edit=False, resume=None):
    """Edit the current working preset, with an explicit readback-only resume path."""
    plan = prepare_preset_edit(exported, edited, destination)
    if not allow_working_edit or expected_hash != plan["hash"]:
        raise QCError("Explicit working-preset permission and the reviewed plan hash are required")
    _require_write_profile(qc, plan["generation"])
    ops = plan["operations"]
    journal = []
    with qc._io_lock:
        start = 0
        if resume is None:
            _observe(qc, plan, plan["baseline_revision"], dirty=False)
        else:
            index = resume.get("operation")
            if (resume.get("plan_hash") != plan["hash"] or type(index) is not int
                    or not 0 <= index < len(ops) or resume.get("expected_after") != ops[index]["after"]):
                raise QCError("Invalid pending-operation checkpoint")
            # No retry of an uncertain send. It must already be visible in readback.
            _observe(qc, plan, ops[index]["after"], dirty=True)
            journal.append({"operation": index, "status": "verified_by_resume_readback",
                            "after": ops[index]["after"]})
            start = index + 1
        for index in range(start, len(ops)):
            op = ops[index]
            _observe(qc, plan, op["before"], dirty=index != 0)
            row, col, param = (op[key] for key in ("row", "column", "param_index"))
            try:
                if op["scene"] is None:
                    qc.set_param_typed(row, col, param, [[op["wire"], None, None]], scene_mode=False)
                else:
                    qc._write_active_scene_param(row, col, param, op["wire"])
                _observe(qc, plan, op["after"], dirty=True)
            except (QCError, BridgeError, OSError) as exc:
                return {"status": "uncertain", "saved": False, "reason": str(exc), "journal": journal,
                        "resume": {"plan_hash": plan["hash"], "operation": index,
                                   "expected_after": op["after"]}}
            journal.append({"operation": index, "status": "verified", "after": op["after"]})
    return {"status": "verified", "saved": False, "plan_hash": plan["hash"], "journal": journal}
