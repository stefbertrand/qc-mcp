"""Offline catalog-backed parameter overlays for preset archives."""
from copy import deepcopy
import hashlib
import json
import math
import re

from . import catalog


def revision(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
                          .encode()).hexdigest()


def without_version_stamps(preset):
    """Copy a preset without the CorOS versions the device restamps on its first edit.
    A preset saved on 4.1.1 reads back as 4.2.0 after any write on 4.2."""
    copy = type(preset)()
    copy.CopyFrom(preset)
    copy.ClearField("modified_version")
    copy.ClearField("oldest_compatible_version")
    return copy


def wire_revision(preset):
    return hashlib.sha256(without_version_stamps(preset)
                          .SerializeToString(deterministic=True)).hexdigest()


def _coordinate(items, key, index, dense_size):
    if type(index) is not int or not 0 <= index < dense_size:
        raise ValueError(f"Invalid {key} index")
    explicit = [item.HasField(key) for item in items]
    if len(items) == dense_size and not any(explicit):
        return items[index]
    matches = [item for item in items if item.HasField(key) and getattr(item, key) == index]
    if not all(explicit) or len(matches) != 1:
        raise ValueError(f"Missing or ambiguous {key}")
    return matches[0]


def parameter_at(preset, row, column, index):
    chain = _coordinate(preset.chains, "row", row, 4)
    model = _coordinate(chain.models, "column", column, 8)
    matches = [param for offset, param in enumerate(model.params)
               if (param.index if param.HasField("index") else offset) == index]
    if type(index) is not int or index < 0 or len(matches) != 1:
        raise ValueError("Missing or ambiguous parameter")
    return model.hash, matches[0]


def _bounds(model_hash, index):
    info = catalog.lookup(model_hash)
    if not info or index >= len(info["params"]):
        raise ValueError("Parameter is missing from the catalog")
    parameter = info["params"][index]
    if parameter["type"] != "float":
        raise ValueError("Only catalogued float parameters are editable")
    try:
        lo, hi = float(parameter["min"]), float(parameter["max"])
    except (TypeError, ValueError) as exc:
        raise ValueError("Parameter has no numeric display range") from exc
    return parameter, lo, hi


def editable(preset, selectors):
    entries = []
    for row, col, index in selectors:
        model_hash, node = parameter_at(preset, row, col, index)
        parameter, lo, hi = _bounds(model_hash, index)
        values = node.param_values
        if (node.expression or len(values) not in ((8,) if node.scene_mode else (1, 8))
                or any(not item.HasField("float_value") for item in values)):
            raise ValueError("Parameter is not a float vector without EXP")
        if not node.scene_mode and len({item.float_value for item in values}) != 1:
            raise ValueError("Fixed parameter copies diverge")
        model = catalog.lookup(model_hash)
        for scene in range(8) if node.scene_mode else (None,):
            value = values[0 if scene is None else scene].float_value
            display = catalog.to_display(model_hash, index, value)
            if not math.isfinite(display) or not lo <= display <= hi:
                raise ValueError("Value is outside the catalog display range")
            entries.append({"row": row, "column": col, "model_hash": model_hash,
                            "model": model["name"], "param_index": index,
                            "parameter": parameter["name"], "unit": parameter["units"],
                            "scene_index": scene, "minimum": lo, "maximum": hi, "value": display})
    return {"schema_version": 1, "preset_revision": wire_revision(preset), "parameters": entries}


def describe_edits(baseline, request):
    """Use one controlled-language request per line, scoped to the exported catalog."""
    result = deepcopy(baseline)
    seen = set()
    for line in request.splitlines():
        match = re.fullmatch(r"(.+) / (.+) = (\d+(?:\.\d+)?) (\S+) \[(fixe|scène [A-H])\]", line)
        if match is None:
            raise ValueError("Expected Model / PARAM = number unit [fixe or scène A–H]")
        model, parameter, value, unit, scene = match.groups()
        key = None if scene == "fixe" else ord(scene[-1]) - ord("A")
        matches = [index for index, entry in enumerate(result["parameters"])
                   if (entry["model"], entry["parameter"], entry["unit"], entry["scene_index"])
                   == (model, parameter, unit, key)]
        if len(matches) != 1 or matches[0] in seen:
            raise ValueError("Sound request is ambiguous, duplicated, or outside the exported catalog")
        seen.add(matches[0])
        result["parameters"][matches[0]]["value"] = float(value)
    if not seen:
        raise ValueError("Empty sound request")
    return result


def plan_edits(preset, scene, baseline, edited):
    if (set(edited) != set(baseline) or edited["schema_version"] != 1
            or edited["preset_revision"] != baseline["preset_revision"]
            or baseline["preset_revision"] != wire_revision(preset)
            or len(edited["parameters"]) != len(baseline["parameters"])):
        raise ValueError("Edited document does not match the baseline revision or schema")
    selectors = list(dict.fromkeys((item["row"], item["column"], item["param_index"])
                                   for item in baseline["parameters"]))
    if baseline != editable(preset, selectors):
        raise ValueError("Exported values or metadata differ from the actual preset")
    desired = type(preset)()
    desired.CopyFrom(preset)
    operations = []
    changes = []
    for previous, edit in zip(baseline["parameters"], edited["parameters"]):
        if {k:v for k,v in previous.items() if k != "value"} != {k:v for k,v in edit.items() if k != "value"}:
            raise ValueError("Only parameter values may change")
        value = edit["value"]
        if (type(value) not in (int, float) or not math.isfinite(value)
                or not edit["minimum"] <= value <= edit["maximum"]):
            raise ValueError("Edited value is outside its display range")
        if previous["value"] == value:
            continue
        row, col, index, model = (edit[k] for k in ("row", "column", "param_index", "model_hash"))
        active_index = edit["scene_index"]
        if active_index is not None and active_index != scene:
            raise ValueError("A scene edit must target the already active scene")
        _, node = parameter_at(desired, row, col, index)
        wire = catalog.to_norm(model, index, value)
        before_revision = wire_revision(desired)
        for target in node.param_values if active_index is None else [node.param_values[active_index]]:
            target.float_value = wire
        after_revision = wire_revision(desired)
        if before_revision != after_revision:
            changes.append({"row": row, "column": col, "param_index": index,
                            "scene": active_index, "unit": edit["unit"],
                            "before": previous["value"], "after": value})
            operations.append({"row": row, "column": col, "param_index": index, "scene": active_index,
                               "wire": wire, "before": before_revision, "after": after_revision})
    plan = {"scene": scene, "operations": operations, "diff": changes}
    return {**plan, "hash": revision(plan)}, desired
