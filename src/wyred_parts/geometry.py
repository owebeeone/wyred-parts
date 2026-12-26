"""Rules for a footprint's geometry that a schema cannot state, and the comparison
of two copies of one footprint. Format: docs/database.md, "Footprint geometry"."""

from __future__ import annotations

import math
from typing import Any, Dict, Iterator, List, Tuple

#: Copies closer than this, in mm, count as the same.
TOLERANCE = 0.001
_EPSILON = 1e-6

_DRAWING_FIELDS = {
    "line": {"points"}, "polygon": {"points"}, "arc": {"start", "mid", "end"},
    "circle": {"centre", "radius"}, "text": {"text", "at", "angle", "size"},
}
_OPTIONAL = {"polygon": {"filled"}, "circle": {"filled"}, "text": {"align", "upright"}}


def _numbers(value: Any) -> Iterator[float]:
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from _numbers(item)
    elif isinstance(value, (int, float)):
        yield value


def _drill_fits(pad: Dict[str, Any]) -> bool:
    """A drill is a circle, or a circle swept along a line. The pad is convex, so
    it holds the drill when both end circles lie inside it."""
    (width, height), (hole_w, hole_h) = pad["size"], pad["drill"]["size"]
    short = min(width, height)
    corner = {"circle": short / 2, "oval": short / 2,
              "roundrect": short * pad.get("corner_ratio", 0)}.get(pad["shape"], 0)
    radius = min(hole_w, hole_h) / 2
    x, y = pad["drill"]["offset"]
    for sign in (-1, 1):
        dx = abs(x + sign * (hole_w / 2 - radius)) - width / 2 + corner
        dy = abs(y + sign * (hole_h / 2 - radius)) - height / 2 + corner
        outside = (math.hypot(max(dx, 0), max(dy, 0)) + min(max(dx, dy), 0) - corner)
        if outside + radius > _EPSILON:
            return False
    return True


def _pad_faults(pad: Dict[str, Any]) -> Iterator[str]:
    if min(pad["size"]) <= 0:
        yield "size must be above zero"
    if pad["shape"] == "circle" and pad["size"][0] != pad["size"][1]:
        yield "a circle needs equal sizes"
    if (pad["shape"] == "roundrect") != ("corner_ratio" in pad):
        yield "corner_ratio goes with roundrect, and only with it"
    elif not 0 <= pad.get("corner_ratio", 0) <= 0.5:
        yield "corner_ratio must be 0 to 0.5"
    if (pad["shape"] == "custom") != ("polygons" in pad):
        yield "polygons go with custom, and only with it"
    if (pad["kind"] != "smd") != ("drill" in pad):
        yield "every kind except smd needs a drill, and smd has none"
    elif "drill" in pad:
        drill = pad["drill"]
        if min(drill["size"]) <= 0:
            yield "drill size must be above zero"
        if drill["shape"] == "round" and drill["size"][0] != drill["size"][1]:
            yield "a round drill needs equal sizes"
    if pad["kind"] in ("through", "edge") and "copper" not in pad:
        yield "a plated hole needs copper"
    if not any(key in pad for key in ("copper", "mask", "paste", "drill")):
        yield "it is on no layer"


def _drawing_faults(drawing: Dict[str, Any]) -> Iterator[str]:
    kind = drawing["kind"]
    need = _DRAWING_FIELDS[kind] | {"kind", "layer", "width"}
    if not need <= set(drawing) <= need | _OPTIONAL.get(kind, set()):
        yield "%s needs exactly the fields %s" % (kind, ", ".join(sorted(need)))
    elif drawing["width"] < 0 or drawing.get("radius", 1) <= 0:
        yield "width and radius must be positive"
    elif len(drawing.get("points", [0] * 3)) < (3 if kind == "polygon" else 2):
        yield "too few points"


def problems(names: List[str], geometry: Dict[str, Any]) -> List[Tuple[str, str]]:
    """(code, message) for each fault in a geometry that satisfies its schema."""
    out: List[Tuple[str, str]] = []
    drawn = {pad["number"] for pad in geometry["pads"]} - {""}
    if drawn != set(names):
        out.append(("GEOMETRY_PADS_DIFFER", "only in the record: %s; only in the "
                    "geometry: %s" % (sorted(set(names) - drawn),
                                      sorted(drawn - set(names)))))
    if not all(map(math.isfinite, _numbers(geometry))):
        return out + [("GEOMETRY_INVALID", "a number is not finite")]
    for index, pad in enumerate(geometry["pads"]):
        label = "pad %r (entry %d): " % (pad["number"], index)
        faults = list(_pad_faults(pad))
        out += [("GEOMETRY_INVALID", label + text) for text in faults]
        if not faults and "drill" in pad and not _drill_fits(pad):
            out.append(("DRILL_OUTSIDE_PAD", label + "drill %s in %s" % (
                pad["drill"]["size"], pad["size"])))
    for index, drawing in enumerate(geometry["drawings"]):
        out += [("GEOMETRY_INVALID", "drawing %d: %s" % (index, text))
                for text in _drawing_faults(drawing)]
    return out


def _same(one: Any, two: Any) -> bool:
    if isinstance(one, dict) and isinstance(two, dict):
        return one.keys() == two.keys() and all(_same(one[k], two[k]) for k in one)
    if isinstance(one, list) and isinstance(two, list):
        return len(one) == len(two) and all(map(_same, one, two))
    if isinstance(one, (int, float)) and isinstance(two, (int, float)):
        return abs(one - two) <= TOLERANCE
    return one == two


def compare(here: List[Dict[str, Any]], there: List[Dict[str, Any]]) -> List[str]:
    """What differs between two lists of pads, one sentence per change."""
    if [p["number"] for p in here] != [p["number"] for p in there]:
        return ["%d pads here, %d there, or numbered differently"
                % (len(here), len(there))]
    groups: Dict[Tuple[str, str], List[str]] = {}
    for one, two in zip(here, there):
        for key in sorted(set(one) | set(two)):
            if not _same(one.get(key), two.get(key)):
                text = "%s here, %s there" % tuple(
                    p.get(key, "not stated") for p in (one, two))
                numbers = groups.setdefault((key, text), [])
                if (one["number"] or "unnumbered") not in numbers:
                    numbers.append(one["number"] or "unnumbered")
    return ["%s of %s: %s" % (key, ", ".join(numbers), text)
            for (key, text), numbers in groups.items()]
