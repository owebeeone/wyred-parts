"""Where a record lives: every path is computed from the record's own facts.

Nobody chooses a folder. ``check`` recomputes the path and rejects a file that
is anywhere else, so two people adding the same part always collide on the
same filename instead of creating two records.

Ids never contain the prefix folder. The prefix only keeps directories small,
so the rule can change later by moving files, without touching a reference.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any, Dict

COMPONENT = "component"
GENERIC = "generic"
FOOTPRINT = "footprint"

#: record type -> top-level folder under db/
FOLDERS = {
    COMPONENT: "components",
    GENERIC: "generics",
    FOOTPRINT: "footprints",
}

#: Modules whose AnchorSCAD classes a record may name as its 3D model. A model is code
#: that runs when a board is generated, so adding a module here is a trust decision.
SHAPE_MODULES = ("wyred_parts.shapes",)

# 74HCT595, SN74HC00: the logic family is the useful prefix, not "sn".
_LOGIC = re.compile(r"[a-z]*(?:54|74)[a-z]+")
# LM317 -> lm, 1N4148 -> 1n, STM32G431 -> stm
_LETTERS = re.compile(r"[0-9]*[a-z]+")
_DIGITS_ONLY_PREFIX = 4


def slug(text: str) -> str:
    """Lower-case file-safe form. Lower case because macOS and Windows treat
    ``LM317`` and ``lm317`` as the same file and Linux does not."""
    out = text.strip().lower().replace("+", "-plus").replace("%", "pct")
    return re.sub(r"[^a-z0-9._-]+", "-", out).strip("-.")


def prefix(part_slug: str) -> str:
    """The folder that groups part numbers: the logic family, else the leading
    letters, else (all-digit numbers) the first four characters."""
    match = _LOGIC.match(part_slug) or _LETTERS.match(part_slug)
    if match:
        return match.group(0)
    return part_slug[:_DIGITS_ONLY_PREFIX].strip("-.")


def record_id(rtype: str, rec: Dict[str, Any]) -> str:
    if rtype == COMPONENT:
        return "%s/%s" % (rec["maker"], slug(rec["mpn"]))
    if rtype == GENERIC:
        return "generic/%s/%s/%s" % (
            rec["kind"], slug(rec["package"]), slug(rec["value"]))
    library, _, name = rec["token"].partition(":")
    return "%s/%s" % (slug(library), slug(name))


def record_path(rtype: str, rec: Dict[str, Any]) -> PurePosixPath:
    """Path relative to db/."""
    folder = PurePosixPath(FOLDERS[rtype])
    if rtype == COMPONENT:
        part = slug(rec["mpn"])
        return folder / rec["maker"] / prefix(part) / (part + ".json")
    if rtype == GENERIC:
        return (folder / rec["kind"] / slug(rec["package"])
                / (slug(rec["value"]) + ".json"))
    library, _, name = rec["token"].partition(":")
    return folder / slug(library) / (slug(name) + ".json")
