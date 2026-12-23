"""Quad Cortex Mini commands for a scene-routed Cory Wong Wah."""
from . import catalog, protocol as P
from .preset_overlay import without_version_stamps
from .transport import QCError


def _pointer(qc, position):
    p = qc.get_setlist_position() or {}
    if (p.get("folder_key") != "/media/p4/Presets/My Presets"
            or p.get("position") != position
            or any(p.get(k) for k in ("is_factory", "is_plugin", "is_downloads"))):
        raise QCError("The active preset slot differs from the requested My Presets slot")


def _read(qc, name, position):
    _pointer(qc, position)
    p = qc.get_current_preset()
    if p is None or p.name != name or len(p.chains) != 4:
        raise QCError("The active preset name or layout differs from the requested state")
    return p


def _check(qc, name, position, row, column):
    firmware = P.parse_version(qc.firmware)
    supported = firmware == (4, 1, 1) or (qc.protocol_version_verified and firmware[:2] == (4, 2))
    if qc.device_type != "ATMA" or not supported:
        raise QCError("Expected Quad Cortex Mini with CorOS 4.1.1 or a verified 4.2 connection")
    if not name or not (0 <= position <= 255 and 0 <= row <= 3 and 0 <= column <= 7):
        raise QCError("Expected a preset name, slot, row and column")


def _update(qc, row):
    msg = P.message_class("Grid")(
        action=P.ACTION["UPDATE"], request_id=qc.next_request_id())
    return msg, msg.preset.chains.add(row=row)


def _settled(preset):
    """Copy a preset without its version stamps and without gain reduction meters,
    which move while audio plays."""
    copy = without_version_stamps(preset)
    for chain in copy.chains:
        for model in chain.models:
            schema = (catalog.lookup(model.hash) or {}).get("params", ())
            for param, info in zip(model.params, schema):
                if info["type"] == "grMeter":
                    param.ClearField("param_values")
    return copy


def _balance(preset, row, column):
    chain = preset.chains[row]
    if not any(p.split >= 0 for p in chain.split_control_points):
        raise QCError("The row has no active split")
    combined = [m for m in chain.combined_splitter if m.hash == 10004 and m.column == column]
    legacy = [m for m in chain.splitter if m.hash == 10002 and m.column == column]
    if (len(combined) != 1 or len(legacy) != 1 or len(combined[0].params) <= 2
            or not legacy[0].params):
        raise QCError("Expected one combined Balance splitter and its legacy mirror")
    if any(v.float_value != 0 for k in (0, 1) for v in combined[0].params[k].param_values):
        raise QCError("Expected Balance mode and Stereo Normal in every scene")
    return combined[0].params[2], legacy[0].params[0]


def describe(preset):
    wahs, splitters = [], []
    for row, chain in enumerate(preset.chains):
        for column, model in enumerate(chain.models):
            if model.hash == 9020:
                wahs.append({"row": row, "column": column,
                             "bypass_expression": [b.expression for b in model.bypass_expression],
                             "bypass": [{"mode_raw": b.type, "delay_ms": b.delay_ms,
                                         "invert": b.invert, "latch": b.latch_emulation}
                                        for b in model.expression_bypass_info]})
        for model in chain.combined_splitter:
            if model.hash == 10004 and len(model.params) > 2:
                p = model.params[2]
                splitters.append({"row": row, "column": model.column, "scene_mode": p.scene_mode,
                                  "balance_raw": [v.float_value for v in p.param_values]})
    return {"name": preset.name, "wahs": wahs, "splitters": splitters}


def set_wah_stop(qc, name, position, row, column, delay_ms=300):
    """Set EXP 1 Stop on a Cory Wong Wah whose eight bypass states are off."""
    _check(qc, name, position, row, column)
    if type(delay_ms) is not int or not 100 <= delay_ms <= 1000:
        raise QCError("Expected a delay between 100 and 1000 ms")
    with qc._io_lock:
        before = _read(qc, name, position)
        models = before.chains[row].models
        if len(models) <= column or models[column].hash != 9020:
            raise QCError("The target cell does not contain a Cory Wong Wah")
        if len(before.bypass) <= row or len(before.bypass[row].colBypass) <= column:
            raise QCError("The target wah has no bypass state")
        states = before.bypass[row].colBypass[column].sceneBypass
        if len(states) != 8 or not all(s.bypass for s in states):
            raise QCError("The target wah must be stored bypassed in all eight scenes")
        model = models[column]
        if len(model.bypass_expression) != 1 or len(model.expression_bypass_info) > 1:
            raise QCError("Unexpected wah bypass expression layout")
        exp = model.bypass_expression[0]
        if exp.expression not in (0, 1) or exp.expression_min != 0 or exp.expression_max != 1:
            raise QCError("Expected a full-range unassigned or EXP 1 bypass")
        if model.expression_bypass_info and (
                exp.expression != 1 or model.expression_bypass_info[0].type != 0
                or model.expression_bypass_info[0].invert or model.expression_bypass_info[0].latch_emulation):
            raise QCError("An existing bypass assignment must already use Stop")
        expected = type(before)()
        expected.CopyFrom(before)
        target = expected.chains[row].models[column]
        target.bypass_expression[0].expression = 1
        detail = (target.expression_bypass_info[0] if target.expression_bypass_info
                  else target.expression_bypass_info.add())
        detail.delay_ms = delay_ms
        if expected != before:
            _pointer(qc, position)
            msg, chain = _update(qc, row)
            block = chain.models.add(column=column)
            block.bypass_expression.extend(target.bypass_expression)
            block.expression_bypass_info.extend(target.expression_bypass_info)
            qc.send("Grid", msg)
        if _settled(_read(qc, name, position)) != _settled(expected):
            raise QCError("Stop readback differed from the expected grid; inspect before retrying")
        return {"changed": expected != before, "expression": 1, "mode": "stop", "delay_ms": delay_ms}


def set_split_balance_scenes(qc, name, position, row, column, branches):
    """Assign the Splitter Balance, then write one confirmed scene at a time."""
    _check(qc, name, position, row, column)
    if len(branches) != 8 or any(b not in ("A", "B") for b in branches):
        raise QCError("Provide eight branch names, A or B, in scene order")
    values = [float(b == "B") for b in branches]
    with qc._io_lock:
        before = _read(qc, name, position)
        params = _balance(before, row, column)
        if all(p.scene_mode and [v.float_value for v in p.param_values] == values for p in params):
            return {"changed": False, "branches": branches}
        if not params[0].scene_mode:
            _pointer(qc, position)
            msg, chain = _update(qc, row)
            chain.combined_splitter.add(column=column).params.add(index=2, scene_mode=True)
            qc.send("Grid", msg)
        assigned = _balance(_read(qc, name, position), row, column)
        if any(not p.scene_mode or len(p.param_values) != 8 for p in assigned):
            raise QCError("The Quad did not confirm the Split Balance scene assignment")
        active = qc.read_state("Scene", timeout_ms=1500, strict=True)
        if active is None or not active.HasField("selected_scene"):
            raise QCError("Could not confirm the starting scene")
        old_values = [v.float_value for v in assigned[0].param_values]
        try:
            for scene, value in enumerate(values):
                if old_values[scene] == value:
                    continue
                _pointer(qc, position)
                qc.confirm_scene(scene)
                _pointer(qc, position)
                msg, chain = _update(qc, row)
                chain.combined_splitter.add(column=column).params.add(
                    index=2).param_values.add().float_value = value
                qc.send("Grid", msg)
        finally:
            _pointer(qc, position)
            qc.confirm_scene(active.selected_scene)
        expected = type(before)()
        expected.CopyFrom(before)
        for target in _balance(expected, row, column):
            target.scene_mode = True
            for param, value in zip(target.param_values, values, strict=True):
                param.float_value = value
        verified = _read(qc, name, position)
        # Scene changes also update the preset's current scene field.
        if verified.HasField("default_scene"):
            expected.default_scene = verified.default_scene
        else:
            expected.ClearField("default_scene")
        if _settled(verified) != _settled(expected):
            raise QCError("Split readback differed from the expected grid; inspect before retrying")
        return {"changed": True, "branches": branches, "balance_raw": values}
