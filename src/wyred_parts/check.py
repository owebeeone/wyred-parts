#!/usr/bin/env python3
"""Check the parts database: ``python3 -m wyred_parts.check``.

Exit 0 when clean, 1 when any record is wrong, 2 when the check itself cannot
run (no wyred-contract checkout, broken schema). Finding codes are listed in
docs/database.md; tests/run_tests.py proves that each one still fires.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, List, Optional, Set, Tuple

from . import concepts, geometry, layout
from .store import (DEFAULT_DB, REGISTRIES, Database, RecordError,
                    canonical_for, facts_sha256, geometry_path, scan)

REPO = Path(__file__).resolve().parents[2]
SCHEMAS = REPO / "schemas"

CODES = (
    "JSON_INVALID", "DUPLICATE_KEY", "NOT_CANONICAL", "UNEXPECTED_FILE",
    "SCHEMA_INVALID", "PATH_MISMATCH", "UNKNOWN_MAKER", "UNKNOWN_SOURCE",
    "EVIDENCE_MISSING", "UNKNOWN_FOOTPRINT", "PIN_DUPLICATE", "PAD_MISSING",
    "PAD_SHARED", "PAD_UNASSIGNED", "UNKNOWN_SUBSTITUTE",
    "SUPPLIER_CODE_REUSED", "REVIEW_STALE", "UNKNOWN_CONCEPT",
    "CONCEPT_CYCLE", "MODEL_NOT_APPROVED",
    "GEOMETRY_MISSING", "GEOMETRY_PADS_DIFFER", "GEOMETRY_INVALID",
    "DRILL_OUTSIDE_PAD",
)

#: optional or required sections whose origin must be stated
EVIDENCED = ("pins", "footprint", "limits", "suppliers", "substitutes", "pads",
             "geometry", "model")


class SetupError(Exception):
    """The check could not run. Never reported as a clean database."""


def _contract_validator() -> ModuleType:
    """wyred-contract's strict subset validator, shared rather than copied."""
    root = Path(os.environ.get("WYRED_CONTRACT_SRC",
                               str(REPO.parent / "wyred-contract")))
    path = root / "tools" / "validate.py"
    if not path.is_file():
        raise SetupError("wyred-contract validator not found: %s "
                         "(set WYRED_CONTRACT_SRC)" % path)
    spec = importlib.util.spec_from_file_location("wyred_parts_validate",
                                                  str(path))
    if spec is None or spec.loader is None:
        raise SetupError("cannot load %s" % path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Schemas:
    def __init__(self) -> None:
        self._mod = _contract_validator()
        try:
            self._set = self._mod.SchemaSet(str(SCHEMAS))
        except self._mod.SetupError as exc:
            raise SetupError(str(exc))

    def problems(self, kind: str, obj: Any) -> List[str]:
        schema, where = self._set.schema_for_kind(kind)
        found: List[Any] = []
        self._mod._validate(obj, schema, self._set, where, "", found)
        return ["%s: %s" % (f.pointer or "/", f.message) for f in found]


def _check_pads(rel: str, rec: Dict[str, Any], footprint: Dict[str, Any],
                errors: List[RecordError]) -> None:
    """Every pin reaches a real pad, and every pad is accounted for."""
    pads = set(footprint["pads"])
    pins: Set[str] = set()
    used: Dict[str, str] = {}
    for pin in rec["pins"]:
        number = pin["number"]
        if number in pins:
            errors.append(RecordError("PIN_DUPLICATE", rel,
                                      "pin %s is listed twice" % number))
        pins.add(number)
        # "no_pad" is a stated reason, so an unnumbered tab is never a guess.
        targets = [] if "no_pad" in pin else pin.get("pads", [number])
        for pad in targets:
            if pad not in pads:
                errors.append(RecordError(
                    "PAD_MISSING", rel, "pin %s needs pad %s, absent from %s"
                    % (number, pad, rec["footprint"])))
            elif pad in used and used[pad] != number:
                errors.append(RecordError(
                    "PAD_SHARED", rel, "pad %s claimed by pins %s and %s"
                    % (pad, used[pad], number)))
            used.setdefault(pad, number)
    spare = sorted(pads - set(used) - set(rec.get("unused_pads", [])))
    if spare:
        errors.append(RecordError(
            "PAD_UNASSIGNED", rel,
            "no pin or unused_pads entry for pad(s) %s" % ", ".join(spare)))


def _check_common(rel: str, rtype: str, rec: Dict[str, Any], db: Database,
                  errors: List[RecordError]) -> None:
    want = layout.record_path(rtype, rec).as_posix()
    if rel != want:
        errors.append(RecordError("PATH_MISMATCH", rel, "belongs at " + want))
    evidence = rec["evidence"]
    for section in EVIDENCED:
        if section in rec and section not in evidence:
            errors.append(RecordError("EVIDENCE_MISSING", rel,
                                      "no source given for " + section))
    if rtype == layout.COMPONENT and "identity" not in evidence:
        errors.append(RecordError("EVIDENCE_MISSING", rel,
                                  "no source given for the maker and number"))
    for section, item in sorted(evidence.items()):
        if item["source"] not in db.sources:
            errors.append(RecordError(
                "UNKNOWN_SOURCE", rel, "%s cites %s, not in sources.json"
                % (section, item["source"])))
    shape = rec.get("model", {}).get("shape", "")
    if shape and shape.split(":")[0] not in layout.SHAPE_MODULES:
        errors.append(RecordError("MODEL_NOT_APPROVED", rel, "%s is not from: %s"
                                  % (shape, ", ".join(layout.SHAPE_MODULES))))
    review = rec["review"]
    if review["state"] != "imported":
        actual = facts_sha256(rec)
        if review["facts_sha256"] != actual:
            errors.append(RecordError(
                "REVIEW_STALE", rel, "facts changed since the review "
                "(now %s); review again" % actual))


def _check_geometry(rel: str, rec: Dict[str, Any], schemas: _Schemas,
                    errors: List[RecordError]) -> None:
    where = geometry_path(rel)
    if "geometry" not in rec:
        errors.append(RecordError("GEOMETRY_MISSING", rel, "expected " + where))
        return
    shapes = rec["geometry"]
    problems = schemas.problems("geometry", shapes)
    if problems:
        errors.append(RecordError("SCHEMA_INVALID", where, "; ".join(problems)))
        return
    for code, msg in geometry.problems(rec["pads"], shapes):
        errors.append(RecordError(code, where, msg))


def check_tree(root: Path = DEFAULT_DB) -> Tuple[Database, List[RecordError]]:
    if not root.is_dir():
        raise SetupError("no database at %s" % root)
    schemas = _Schemas()
    db, errors = scan(root)
    for name in REGISTRIES:
        if not (root / (name + ".json")).is_file():
            raise SetupError("missing %s.json" % name)
        for msg in schemas.problems(name, getattr(db, name)):
            errors.append(RecordError("SCHEMA_INVALID", name + ".json", msg))
    for rtype, records in db.files.items():
        for rel in list(records):
            # The geometry has its own schema and is checked by _check_geometry.
            problems = schemas.problems(rtype, {
                key: val for key, val in records[rel].items()
                if (rtype, key) != (layout.FOOTPRINT, "geometry")})
            if problems:
                errors.append(RecordError("SCHEMA_INVALID", rel,
                                          "; ".join(problems)))
                # Later checks rely on the shape, so drop the record here.
                del records[rel]

    for rel, rec in db.files[layout.FOOTPRINT].items():
        _check_common(rel, layout.FOOTPRINT, rec, db, errors)
        _check_geometry(rel, rec, schemas, errors)
        for item in rec.get("geometry", {}).get("differences", []):
            if item["source"] not in db.sources:
                errors.append(RecordError("UNKNOWN_SOURCE", rel, item["source"]))

    for code, msg in concepts.problems(db.concepts):
        errors.append(RecordError(code, "concepts.json", msg))

    footprints = db.by_id(layout.FOOTPRINT)
    known = set(db.by_id(layout.COMPONENT)) | set(db.by_id(layout.GENERIC))
    codes: Dict[Tuple[str, str], str] = {}
    for rtype in (layout.COMPONENT, layout.GENERIC):
        for rel, rec in db.files[rtype].items():
            _check_common(rel, rtype, rec, db, errors)
            if rec["kind"] not in db.concepts:
                errors.append(RecordError("UNKNOWN_CONCEPT", rel, rec["kind"]))
            if rtype == layout.COMPONENT and rec["maker"] not in db.makers:
                errors.append(RecordError(
                    "UNKNOWN_MAKER", rel,
                    "%s is not in makers.json" % rec["maker"]))
            if rec["footprint"] in footprints:
                _check_pads(rel, rec, footprints[rec["footprint"]], errors)
            else:
                errors.append(RecordError("UNKNOWN_FOOTPRINT", rel,
                                          rec["footprint"]))
            for other in rec.get("substitutes", []):
                if other not in known:
                    errors.append(RecordError("UNKNOWN_SUBSTITUTE", rel, other))
            for item in rec.get("suppliers", []):
                key = (item["supplier"], item["code"])
                if codes.setdefault(key, rel) != rel:
                    errors.append(RecordError(
                        "SUPPLIER_CODE_REUSED", rel, "%s %s is also on %s"
                        % (key[0], key[1], codes[key])))
    errors.sort(key=lambda e: (e.path, e.code, e.msg))
    return db, errors


def _format(root: Path) -> int:
    """Rewrite files canonically. Content is unchanged; bad JSON is left alone."""
    changed = 0
    for path in sorted(root.rglob("*.json")):
        text = path.read_text(encoding="utf-8")
        try:
            want = canonical_for(path.name, json.loads(text))
        except ValueError:
            continue
        if want != text:
            path.write_text(want, encoding="utf-8")
            changed += 1
    return changed


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="wyred_parts.check",
                                 description="Check the parts database.")
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--format", action="store_true",
                    help="first rewrite files as canonical JSON")
    ap.add_argument("--facts-hash", metavar="ID",
                    help="print the hash a reviewer records for one part")
    args = ap.parse_args(argv)
    try:
        if args.format:
            print("formatted %d file(s)" % _format(args.db))
        db, errors = check_tree(args.db)
    except SetupError as exc:
        print("SETUP ERROR: %s" % exc, file=sys.stderr)
        return 2
    if args.facts_hash:
        for rtype in layout.FOLDERS:
            rec = db.by_id(rtype).get(args.facts_hash)
            if rec is not None:
                print("%s %s" % (rtype, facts_sha256(rec)))
    for err in errors:
        print("FAIL %s" % err)
    total = sum(len(records) for records in db.files.values())
    print("PARTS DATABASE: %s (%d readable record(s), %d problem(s))"
          % ("FAIL" if errors else "PASS", total, len(errors)))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
