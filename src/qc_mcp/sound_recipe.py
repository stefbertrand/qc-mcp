"""Resolve a constrained musical recipe into catalog-backed preset declarations."""
from __future__ import annotations

import math
import re

from . import catalog

_NUMBER = r"(\d+(?:\.\d+)?)"
_GLASS_VERSE = re.compile(
    rf"Glass verse\. Fixed wah {_NUMBER} %, echo high-pass {_NUMBER} Hz, "
    rf"mix {_NUMBER} %, feedback {_NUMBER} %\."
)


def _model(exact_name):
    matches = [model for model in catalog.find(exact_name) if model["name"] == exact_name]
    if len(matches) != 1:
        raise ValueError(f"Catalog model is missing or ambiguous: {exact_name}")
    return matches[0]


def _parameter(model, name, unit, value):
    matches = [(index, param) for index, param in enumerate(model["params"])
               if param["name"] == name and param["units"] == unit]
    if len(matches) != 1:
        raise ValueError(f"Catalog parameter is missing or ambiguous: {name} ({unit})")
    index, param = matches[0]
    lo, hi = float(param["min"]), float(param["max"])
    if param["type"] != "float" or not math.isfinite(value) or not lo <= value <= hi:
        raise ValueError(f"{name} must be a float in {lo:g}–{hi:g} {unit}")
    wire = catalog.to_norm(model["id"], index, value)
    return {"index": index, "name": name, "scene_mode": False,
            "wire": [{"type": "float", "value": wire} for _ in range(8)]}, {
                "parameter": name, "index": index, "value": value, "unit": unit,
            }


def glass_verse(description):
    """Compile the documented Glass verse syntax without choosing a device or slot."""
    match = _GLASS_VERSE.fullmatch(description) if isinstance(description, str) else None
    if not match:
        raise ValueError("Description does not match the supported Glass verse syntax")
    wah, high_pass, mix, feedback = map(float, match.groups())
    blocks = []
    display = []
    for column, (device, settings) in enumerate((
        ("Cory Wong Wah", (("POSITION", "%", wah),)),
        ("Plini Delay", (("HIGH PASS", "Hz", high_pass), ("MIX", "%", mix), ("FEEDBACK", "%", feedback))),
    )):
        model = _model(device)
        parameters, units = zip(*[_parameter(model, *setting) for setting in settings])
        blocks.append({"id": f"r0c{column}", "row": 0, "column": column,
                       "model_id": model["id"], "model_name": model["name"],
                       "parameters": list(parameters)})
        display.append({"model": model["name"], "row": 0, "column": column,
                        "parameters": list(units)})
    return {"name": "Glass Verse", "description": description,
            "blocks": blocks, "display": display}
