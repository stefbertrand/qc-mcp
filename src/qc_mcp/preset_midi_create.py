"""Creation of one MIDI Out message in a verified empty working-preset slot."""
from . import protocol
from .backend import BridgeError
from .preset_edit import _snapshot
from .preset_overlay import revision, wire_revision
from .transport import QCError

FIELDS = ("type", "channel", "param1", "param2", "param3")
BANK_DISABLED = 0xFFFFFFFF


def _integer(value, minimum, maximum, name):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer in {minimum}–{maximum}")
    return value


def _encoded(message):
    kind = message.get("type")
    channel = _integer(message.get("channel"), 1, 16, "channel")
    if kind == "PC" and set(message) == {"type", "channel", "program"}:
        data = (3, channel, BANK_DISABLED, BANK_DISABLED,
                _integer(message["program"], 0, 127, "program"))
    elif kind == "CC" and set(message) == {"type", "channel", "controller", "value"}:
        controller = _integer(message["controller"], 0, 127, "controller")
        value = _integer(message["value"], 0, 127, "value")
        # Fixed footswitch CC can read its value from param2; match both copies.
        data = (1, channel, controller, value, value)
    else:
        raise ValueError("Expected PC with channel and program, or CC with channel, controller and value")
    return dict(zip(FIELDS, data))


def _group(preset, source):
    if len(preset.midi_messages) != 12 or len(preset.midi_messages_general_v2) != 120:
        raise QCError("The preset does not have the qualified 12-slot MIDI groups")
    if source == -1:
        return preset.midi_messages
    return preset.midi_messages_general_v2[source * 12:(source + 1) * 12]


def _projection(before, source, slot, encoded):
    original = _group(before, source)[slot]
    # Empty includes field presence and unknown fields, not just a zero type.
    if original != type(original)():
        raise QCError("The requested MIDI Out slot is occupied or opaque")
    desired = type(before)()
    desired.CopyFrom(before)
    _group(desired, source)[slot].CopyFrom(type(original)(**encoded))
    projected = [wire_revision(desired)]
    if slot == 0 and source >= 0:
        if len(before.midi_messages_general) != 10:
            raise QCError("First-slot creation requires the qualified legacy MIDI mirror layout")
        legacy = before.midi_messages_general[source]
        if legacy != original:
            raise QCError("First-slot creation could overwrite an existing legacy MIDI message")
        # With an initially empty first slot, ATMA may mirror its new PC/CC
        # into the matching legacy entry. All other bytes must still agree.
        desired.midi_messages_general[source].CopyFrom(_group(desired, source)[0])
        projected.append(wire_revision(desired))
    return projected


def create_message(qc, source, slot, message, identity, expected_revision, *,
                   confirm=False, plan_hash="", resume=None):
    """Preview, create once or reconcile a prior creation by readback only."""
    _integer(source, -1, 7, "source")
    _integer(slot, 0, 11, "slot")
    encoded = _encoded(message)
    if (qc.device_type != "ATMA" or protocol.parse_version(qc.firmware) != (4, 1, 1)
            or not qc.protocol_version_verified or qc.protocol_version != "4.1"):
        raise QCError("MIDI Out creation requires verified Quad Cortex Mini / CorOS 4.1.1")
    if not expected_revision:
        raise ValueError("Pass preset_revision from get_preset_midi_out")
    request = {"identity": identity, "source": source, "slot": slot, "wire": encoded,
               "before_revision": expected_revision}
    with qc._io_lock:
        current, preset, scene, dirty, _ = _snapshot(qc)
        if current != identity:
            raise QCError("The active preset identity differs")
        current_revision = wire_revision(preset)
        if resume is not None:
            proposed = resume.get("plan", {})
            if (not plan_hash or revision(proposed) != plan_hash
                    or any(proposed.get(key) != value for key, value in request.items())):
                raise QCError("The resume checkpoint differs from the reviewed MIDI plan")
            if (scene != proposed.get("scene") or not dirty
                    or current_revision not in proposed.get("after_revisions", [])
                    or any(getattr(_group(preset, source)[slot], key) != value
                           for key, value in encoded.items())):
                raise QCError("Full readback does not establish that the MIDI creation landed")
            return {"status": "verified_by_resume_readback", "saved": False,
                    "revision": current_revision}
        if current_revision != expected_revision:
            raise QCError("The working preset revision changed; inspect it before creating a message")
        plan = {**request, "scene": scene, "dirty": dirty,
                "after_revisions": _projection(preset, source, slot, encoded)}
        digest = revision(plan)
        checkpoint = {"plan": plan}
        if not confirm:
            return {"status": "preview", "saved": False, "hash": digest, **checkpoint}
        if digest != plan_hash:
            raise QCError("Confirm the exact reviewed MIDI plan hash")

        slots = list(_group(preset, source))
        slots[slot] = type(slots[slot])(**encoded)
        attempts = qc.__dict__.setdefault("_attempted_midi_creations", set())
        if digest in attempts:
            raise QCError("This MIDI creation was already attempted; use readback-only resume")
        check_identity, check, check_scene, check_dirty, _ = _snapshot(qc)
        if (check_identity != identity or check != preset
                or check_scene != scene or check_dirty != dirty):
            raise QCError("The working preset changed during MIDI write preflight")
        attempts.add(digest)
        try:
            qc._write_preset_midi_group(source, slots)
            observed, after, actual_scene, modified, _ = _snapshot(qc)
            after_revision = wire_revision(after)
            if (observed != identity or actual_scene != scene or not modified
                    or after_revision not in plan["after_revisions"]):
                raise QCError("Full preset readback differs from the reviewed MIDI projection")
        except (QCError, BridgeError, OSError) as exc:
            return {"status": "uncertain", "saved": False, "reason": str(exc),
                    "hash": digest, "resume": checkpoint}
        return {"status": "verified", "saved": False, "revision": after_revision}
