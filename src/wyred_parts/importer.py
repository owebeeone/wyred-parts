"""Turn harvested boards into "imported" records.

    python3 -m wyred_parts.importer [--harvest-dir DIR] [--dry-run]

Inputs: imports/<board>.json (decisions a person or agent made, in git),
<harvest-dir>/<board>.json (written by wyred_kicad.harvest) and
<harvest-dir>/geometry.json (written by wyred_kicad.footprint_geometry). Outputs:
records under db/ and imports/<board>.map.json, which says what each reference on
that board is.

It never guesses. Chip resistors and capacitors follow a rule; everything else
needs a decision, and a reference without one stops the import. Records that
someone has reviewed are never overwritten.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import geometry, layout
from .store import (DEFAULT_DB, canonical, canonical_for, geometry_path,
                    read_json)

REPO = Path(__file__).resolve().parents[2]
IMPORTS = REPO / "imports"
HARVEST = REPO / "build" / "harvest"

KICAD = "kicad-footprints"
_PASSIVE_REF = re.compile(r"([RC])\d+$")
_CHIP = re.compile(r":[RC]_(\d{4})_")
_SCALE = {"p": "1e-12", "n": "1e-9", "u": "1e-6", "m": "1e-3", "": "1",
          "k": "1e3", "M": "1e6"}
_CHIP_METRIC = {"0402": "1005", "0603": "1608", "0805": "2012",
                "1206": "3216", "1210": "3225"}


class ImportProblem(Exception):
    """Something needs a decision before the import can be honest."""


def parse_value(text: str, unit: str) -> Tuple[str, float]:
    """("4R7", "ohm") -> ("4.7ohm", 4.7). The text is one agreed spelling, and
    spells out milli and mega because file names ignore case."""
    match = re.match(r"^([\d.]+)\s*([pnuµmkKMR]?)(\d*)\s*[FΩ]?$", text.strip())
    if match is None:
        raise ImportProblem("cannot read value %r" % text)
    whole, scale, rest = match.groups()
    scale = {"K": "k", "R": "", "µ": "u"}.get(scale, scale)
    number = Decimal(whole + ("." + rest if rest else ""))
    shown = format(number.normalize(), "f")
    if unit == "ohm":
        label = {"": "ohm", "k": "k", "M": "meg", "m": "mohm"}.get(scale)
    else:
        label = scale + unit if scale else None
    if label is None:
        raise ImportProblem("value %r has an unexpected scale" % text)
    return shown + label, float(number * Decimal(_SCALE[scale]))


def _limit(name: str, value: float, unit: str, kind: str) -> Dict[str, Any]:
    return {"name": name, "value": value, "unit": unit, "type": kind}


def passive(comp: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The decision for a chip resistor or capacitor, or None if it is not one."""
    ref = _PASSIVE_REF.match(comp["ref"])
    chip = _CHIP.search(comp["footprint"])
    if ref is None or chip is None:
        return None
    resistor = ref.group(1) == "R"
    text, _, rating = comp["value"].partition("/")
    remarks = "%s %s" % (rating, comp.get("bom", {}).get("remarks", ""))
    if resistor:
        value, number = parse_value(text, "ohm")
        limits = [_limit("resistance", number, "ohm", "nominal")]
    else:
        value, number = parse_value(text, "F")
        limits = [_limit("capacitance", number, "F", "nominal")]
    volts = re.search(r"\b(\d+)V\b", remarks)
    dielectric = re.search(r"\b(X[57][RST]|C0G)\b", remarks)
    tolerance = re.search(r"([\d.]+)%", remarks)
    if volts:
        limits.append(_limit("voltage_rating", float(volts.group(1)), "V",
                             "operating_max"))
    ratings = [m.group(0) for m in (tolerance, volts, dielectric) if m]
    noun = "resistor" if resistor else "capacitor"
    package = chip.group(1)
    letter = "R" if resistor else "C"
    return {
        "kind": "ceramic_capacitor" if dielectric else noun,
        "package": package,
        "generic": " ".join([value] + ratings),
        "description": "%s %s chip %s%s" % (
            value, package, noun,
            "" if ratings else "; ratings not stated by the board"),
        "limits": limits,
        # One land pattern per size; the board map keeps the board's own.
        "standard_footprint": "%s_SMD:%s_%s_%sMetric" % (
            noun.capitalize(), letter, package, _CHIP_METRIC[package]),
    }


class _Import:
    def __init__(self, makers: Dict[str, Any],
                 copies: Dict[str, List[Dict[str, Any]]],
                 sources: Dict[Optional[str], str]) -> None:
        #: footprint token -> every copy found; board name -> its source. The
        #: board None is KiCad's own library.
        self.copies = copies
        self.sources = {None: KICAD, **sources}
        self.records: Dict[str, Dict[str, Any]] = {}
        self.used_makers: Dict[str, Any] = {}
        self.aliases = {}
        for slug, item in makers.items():
            for name in [item["name"]] + item.get("aliases", []):
                self.aliases[name.lower()] = (slug, item["name"])

    def maker(self, name: str) -> str:
        if name.lower() not in self.aliases:
            raise ImportProblem("maker %r is not in imports/makers.json" % name)
        slug, shown = self.aliases[name.lower()]
        self.used_makers[slug] = {"name": shown}
        return slug

    def footprint(self, token: str, pads: List[str], standard: bool,
                  board: Dict[str, Any]) -> str:
        lib, _, name = token.partition(":")
        cite = ({"source": KICAD,
                 "ref": "%s.pretty/%s.kicad_mod" % (lib, name)} if standard
                else {"source": board["source"],
                      "ref": "%s, footprint %s" % (board["pcb"], token)})
        bare = board.get("unnumbered_holes", {}).get(token, {}).get("numbers", [])
        rec = {"schema_rev": 0, "token": token,
               "pads": [pad for pad in pads if pad not in bare],
               "geometry": self.geometry(token, cite),
               "evidence": {"pads": cite, "geometry": cite},
               "review": {"state": "imported"}}
        self._add(layout.FOOTPRINT, rec)
        return layout.record_id(layout.FOOTPRINT, rec)

    def geometry(self, token: str, cite: Dict[str, str]) -> Dict[str, Any]:
        """The copy the evidence cites, and how the other copies' pads differ."""
        copies = [({"source": self.sources[copy["board"]], "ref": copy["ref"]}, copy)
                  for copy in self.copies.get(token, [])]
        chosen = [copy for where, copy in copies if where == cite]
        if len(chosen) != 1:
            raise ImportProblem("%s: geometry.json has %d copies from %s, %s" % (
                token, len(chosen), cite["source"], cite["ref"]))
        out = {key: chosen[0][key] for key in ("pads", "drawings")}
        differences = []
        for where, copy in copies:
            others = [(where["ref"], copy["pads"])] + [
                ("%s, on %s" % (where["ref"], odd["ref"]), odd["pads"])
                for odd in copy.get("odd_copies", [])]
            for ref, pads in others:
                changes = geometry.compare(out["pads"], pads)
                if changes:
                    differences.append({"source": where["source"], "ref": ref,
                                        "changes": changes})
        if differences:
            out["differences"] = differences
        return out

    def _add(self, rtype: str, rec: Dict[str, Any]) -> None:
        rel = layout.record_path(rtype, rec).as_posix()
        have = self.records.setdefault(rel, rec)
        if have is rec:
            return
        for key in ("token", "pads", "geometry", "kind", "pins", "footprint", "limits",
                    "mpn", "value"):
            if have.get(key) != rec.get(key):
                raise ImportProblem("%s: two uses disagree about %s: %s / %s" % (
                    rel, key, have.get(key), rec.get(key)))
        if "suppliers" in rec and "suppliers" not in have:
            have["suppliers"] = rec["suppliers"]
            have["evidence"]["suppliers"] = rec["evidence"]["suppliers"]

    def part(self, comp: Dict[str, Any], choice: Dict[str, Any],
             board: Dict[str, Any], footprint: str) -> str:
        ref, bom = comp["ref"], comp.get("bom", {})
        # A decision may cite a source other than the board: {"source": .., "ref": ..}
        cite = lambda where: (where if isinstance(where, dict) else  # noqa: E731
                              {"source": board["source"], "ref": where})
        pins = [dict(pin) for pin in comp.get("pins", [])]
        for pin in pins:
            pin.update(choice.get("pins", {}).get(pin["number"], {}))
        rec: Dict[str, Any] = {
            "schema_rev": 0, "kind": choice["kind"],
            "package": choice["package"], "description": choice["description"],
            "footprint": footprint, "pins": pins,
            "evidence": {
                "footprint": cite("%s %s" % (board["pcb"], ref)),
                "pins": cite("%s %s, symbol %s" % (
                    board["schematic"], ref, comp.get("symbol", "none")))},
            "review": {"state": "imported"},
        }
        if "standard_footprint" in choice:
            token = choice["standard_footprint"].replace(":", ".pretty/")
            rec["evidence"]["footprint"] = {"source": "kicad-footprints",
                                            "ref": token + ".kicad_mod"}
        if choice.get("limits"):
            rec["limits"] = choice["limits"]
            rec["evidence"]["limits"] = cite(choice.get(
                "limits_from", "%s %s, value and remarks"
                % (board["parts_list"], ref)))
        if choice.get("unused_pads"):
            rec["unused_pads"] = choice["unused_pads"]
        if bom.get("lcsc", "-") != "-":
            rec["suppliers"] = [{"supplier": "lcsc", "code": bom["lcsc"]}]
            rec["evidence"]["suppliers"] = cite(
                "%s %s" % (board["parts_list"], ref))
        if "generic" in choice:
            rtype = layout.GENERIC
            rec["value"] = choice["generic"]
        else:
            rtype = layout.COMPONENT
            listed = "maker" not in choice
            maker = choice.get("maker", bom.get("maker", ""))
            rec["maker"] = self.maker(maker)
            rec["mpn"] = choice.get("mpn", bom.get("mpn", ""))
            if "datasheet" in choice:
                rec["datasheet"] = choice["datasheet"]
            rec["evidence"]["identity"] = cite(
                choice["identity"] if isinstance(choice.get("identity"), dict) else
                "%s %s" % (board["parts_list"], ref) if listed else
                "%s %s, value %s; %s" % (board["schematic"], ref, comp["value"],
                                         choice["identity"]))
        self._add(rtype, rec)
        return layout.record_id(rtype, rec)


def _decisions(board: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for item in board["decisions"]:
        for ref in item["refs"]:
            if ref in out:
                raise ImportProblem("%s is decided twice" % ref)
            out[ref] = item
    return out


def _decide(comp: Dict[str, Any], chosen: Dict[str, Dict[str, Any]],
            ) -> Dict[str, Any]:
    ref = comp["ref"]
    if ref in chosen:
        choice = chosen[ref]
        if choice["value"] not in ("*", comp["value"]):
            raise ImportProblem("%s: decided for value %r, board says %r" % (
                ref, choice["value"], comp["value"]))
        return choice
    choice = passive(comp)
    if choice is None:
        raise ImportProblem("%s (%s, %s) has no decision" % (
            ref, comp["value"], comp["footprint"]))
    if comp.get("bom", {}).get("mpn"):
        del choice["generic"], choice["standard_footprint"]
    return choice


def run_board(state: _Import, board: Dict[str, Any],
              harvest: Dict[str, Any]) -> Dict[str, Any]:
    chosen = _decisions(board)
    refs = {comp["ref"] for comp in harvest["components"]}
    if set(chosen) - refs:
        raise ImportProblem("decisions for absent references: %s"
                            % sorted(set(chosen) - refs))
    parts: Dict[str, Any] = {}
    for comp in harvest["components"]:
        choice = _decide(comp, chosen)
        facts = harvest["footprints"][comp["footprint"]]
        own = state.footprint(comp["footprint"], comp["pads"],
                              facts["pads_match_kicad_library"], board)
        entry: Dict[str, Any] = {"footprint": own, "part": None}
        if "not_a_part" in choice:
            entry["why"] = choice["not_a_part"]
        elif "undecided" in choice:
            entry["undecided"] = choice["undecided"]
        else:
            used = own
            if "standard_footprint" in choice:
                used = state.footprint(choice["standard_footprint"],
                                       ["1", "2"], True, board)
            entry["part"] = state.part(comp, choice, board, used)
        if parts.setdefault(comp["ref"], entry) != entry:
            raise ImportProblem("%s appears twice and differs" % comp["ref"])
    return {"board": board["name"], "parts": parts}


def _write(root: Path, state: _Import) -> Tuple[int, List[str]]:
    kept: List[str] = []
    for rel, rec in sorted(state.records.items()):
        path, shapes = root / rel, root / geometry_path(rel)
        if path.is_file():
            old = read_json(path, rel)
            if "geometry" in rec and shapes.is_file():
                old["geometry"] = read_json(shapes, geometry_path(rel))
            # Models are added by hand; no board file supplies them.
            if "model" in old and "model" not in rec:
                rec = {**rec, "model": old["model"], "evidence": {
                    **rec["evidence"], "model": old["evidence"]["model"]}}
            if old["review"]["state"] != "imported":
                if {**old, "review": 0} != {**rec, "review": 0}:
                    kept.append(rel)
                continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if "geometry" in rec:
            shapes.write_text(canonical_for(shapes.name, rec["geometry"]),
                              encoding="utf-8")
            rec = {key: val for key, val in rec.items() if key != "geometry"}
        path.write_text(canonical(rec), encoding="utf-8")
    makers = root / "makers.json"
    known = read_json(makers, "makers.json") if makers.is_file() else {}
    makers.write_text(canonical({**known, **state.used_makers}),
                      encoding="utf-8")
    return len(state.records), kept


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m wyred_parts.importer")
    ap.add_argument("--harvest-dir", type=Path, default=HARVEST)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    order = read_json(IMPORTS / "boards.json", "boards.json")
    boards = {name: read_json(IMPORTS / (name + ".json"), name) for name in order}
    shapes = json.loads((args.harvest_dir / "geometry.json")
                        .read_text(encoding="utf-8"))
    state = _Import(read_json(IMPORTS / "makers.json", "makers.json"),
                    shapes["footprints"],
                    {name: board["source"] for name, board in boards.items()})
    maps: Dict[str, Dict[str, Any]] = {}
    problems: List[str] = []
    for name in order:
        try:
            harvest = json.loads((args.harvest_dir / (name + ".json"))
                                 .read_text(encoding="utf-8"))
            maps[name] = run_board(state, boards[name], harvest)
        except ImportProblem as exc:
            problems.append("%s: %s" % (name, exc))
    for text in problems:
        print("IMPORT PROBLEM: " + text, file=sys.stderr)
    if problems:
        return 1
    if not args.dry_run:
        count, kept = _write(args.db, state)
        for name, result in maps.items():
            (IMPORTS / (name + ".map.json")).write_text(
                canonical(result), encoding="utf-8")
        print("wrote %d records" % (count - len(kept)))
        for rel in kept:
            print("KEPT reviewed record that now differs: " + rel)
    for name, result in maps.items():
        items = result["parts"].values()
        print("%s: %d references, %d with a part, %d undecided" % (
            name, len(items), sum(bool(i["part"]) for i in items),
            sum("undecided" in i for i in items)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
