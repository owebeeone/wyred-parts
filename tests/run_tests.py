#!/usr/bin/env python3
"""wyred-parts acceptance — ``python3 tests/run_tests.py``. Exit 0 iff all pass.

1. fence   — src/ imports only the standard library and wyred_parts.
2. layout  — the folder rule gives the documented answer for real part numbers.
3. shipped — the committed db/ is clean and git does not ignore any of it.
4. codes   — each finding code is provoked by one deliberate fault injected
             into a clean database, and nothing else fires with it. A code in
             ``check.CODES`` without a case here fails the run.
5. review  — a reviewed record passes, and a later edit makes it stale.
6. import  — values are read correctly, and an undecided or changed part stops
             the import instead of being guessed.
7. find    — every backend gives the answers written here, and all backends
             agree on every concept. Gyldan is skipped, loudly, if absent.
8. geometry — each way a pad or drawing can be wrong is refused, every shipped
             footprint has geometry, and copies that differ are reported.
9. boards  — every reference on the three boards has a part, or a reason.
10. modules — the ESP32 modules have the pins of the datasheet's own tables, and pads
             at the distances its drawings state.
"""

from __future__ import annotations

import ast
import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src"
sys.path.insert(0, str(SRC))

from wyred_parts import check, find, importer, layout, models  # noqa: E402
from wyred_parts import geometry as shapes  # noqa: E402
from wyred_parts.store import (RecordError, canonical, canonical_for,  # noqa: E402
                               facts_sha256, load)

FAILURES: List[str] = []
SHA = "0" * 64


def expect(label: str, ok: bool, detail: str = "") -> None:
    print("%s %s%s" % ("PASS" if ok else "FAIL", label,
                       "" if ok else "  -- " + detail))
    if not ok:
        FAILURES.append(label)


def test_fence() -> None:
    allowed = set(sys.stdlib_module_names) | {"wyred_parts"}
    bad = []
    for path in sorted(SRC.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
            extra = {"backend_gyldan.py": {"gyldan", "gyldan_shared"},
                     "shapes.py": {"anchorscad"}}.get(path.name, set())
            if any(n.endswith("shapes") for n in names) or (
                    isinstance(node, ast.ImportFrom)
                    and any(a.name == "shapes" for a in node.names)):
                bad.append("%s imports the shapes" % path.name)
            bad += ["%s: %s" % (path.name, n) for n in names
                    if n.split(".")[0] not in allowed | extra]
    expect("fence: gyldan and anchorscad each stay in one module", not bad, "; ".join(bad))


PREFIXES = {
    "LM317": "lm", "XC6206P332MR": "xc", "74HCT595": "74hct",
    "SN74HC595DR": "sn74hc", "STM32G431CBU6": "stm", "RP2040": "rp",
    "1N4148": "1n", "2N7002": "2n", "W25Q16JVUXIQ": "w", "TPS62840": "tps",
    "532610271": "5326", "47": "47",
}


def test_layout() -> None:
    for mpn, want in PREFIXES.items():
        got = layout.prefix(layout.slug(mpn))
        expect("layout: %s -> %s/" % (mpn, want), got == want, got)
    expect("layout: '+' variants stay distinct",
           layout.slug("MAX3232ESE+") != layout.slug("MAX3232ESE"))
    expect("layout: '/' cannot create a folder",
           "/" not in layout.slug("LM317T/NOPB"))


def test_shipped() -> None:
    _db, errors = check.check_tree()
    expect("shipped: db/ is clean", not errors, "; ".join(map(str, errors)))
    files = [str(p) for p in sorted((REPO / "db").rglob("*.json"))]
    proc = subprocess.run(["git", "check-ignore", "--no-index"] + files,
                          cwd=REPO, capture_output=True, text=True)
    # 1 = nothing ignored; 0 = something ignored; anything else = git failed
    expect("shipped: git ignores no record", proc.returncode == 1,
           proc.stdout + proc.stderr)


Tree = Dict[str, Any]
PART = "components/acme/lm/lm1.json"
FOOT = "footprints/pkg/three.json"
GEO = "footprints/pkg/three.geometry.json"
RES = "generics/resistor/0402/10k.json"


def clean_tree() -> Tree:
    cite = {"source": "src", "ref": "p1"}
    pins = [{"number": "1", "name": "IN", "role": "power_in"},
            {"number": "2", "name": "OUT", "role": "power_out"},
            {"number": "4", "name": "TAB", "role": "passive",
             "no_pad": "tab is unnumbered on this footprint"}]
    base = {"schema_rev": 0, "description": "d", "footprint": "pkg/three",
            "pins": pins, "unused_pads": ["3"],
            "evidence": {"pins": cite, "footprint": cite},
            "review": {"state": "imported"}}
    part = copy.deepcopy(base)
    part.update(maker="acme", mpn="LM1", kind="regulator", package="X",
                suppliers=[{"supplier": "shop", "code": "C1"}])
    part["evidence"].update(suppliers=cite, identity=cite)
    res = copy.deepcopy(base)
    res.update(kind="resistor", package="0402", value="10k")
    pad = {"shape": "rect", "angle": 0, "size": [1, 2], "kind": "smd",
           "copper": ["front"], "mask": ["front"], "paste": ["front"]}
    hole = {"number": "3", "shape": "circle", "at": [0, 5], "angle": 0,
            "size": [2, 2], "kind": "through", "copper": ["front", "back"],
            "drill": {"shape": "round", "size": [1, 1], "offset": [0, 0]}}
    return copy.deepcopy({
        "concepts.json": {
            "part": {"name": "Part", "parents": []},
            "regulator": {"name": "Regulator", "parents": ["part"]},
            "resistor": {"name": "Resistor", "parents": ["part"]}},
        "makers.json": {"acme": {"name": "Acme"}},
        "sources.json": {"src": {"title": "t", "url": "u", "revision": "r",
                                 "licence": "l"}},
        PART: part, RES: res,
        FOOT: {"schema_rev": 0, "token": "Pkg:Three", "pads": ["1", "2", "3"],
               "evidence": {"pads": cite, "geometry": cite},
               "review": {"state": "imported"}},
        GEO: {"pads": [{**pad, "number": "1", "at": [-2, 0]},
                       {**pad, "number": "2", "at": [2, 0]}, hole],
              "drawings": [{"kind": "line", "layer": "front_print", "width": 0.1,
                            "points": [[0, 0], [1, 1]]}]},
    })


def run_tree(tree: Tree) -> List[RecordError]:
    """Values that are ``str`` are written verbatim, to inject bad bytes."""
    with tempfile.TemporaryDirectory() as tmp:
        for rel, obj in tree.items():
            path = Path(tmp) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(obj if isinstance(obj, str) else canonical_for(rel, obj),
                            encoding="utf-8")
        return check.check_tree(Path(tmp))[1]


def _move(tree: Tree) -> None:
    tree["components/acme/lm1.json"] = tree.pop(PART)


def _reuse_code(tree: Tree) -> None:
    tree[RES]["suppliers"] = copy.deepcopy(tree[PART]["suppliers"])
    tree[RES]["evidence"]["suppliers"] = {"source": "src", "ref": "p1"}


def _substitute(tree: Tree) -> None:
    tree[PART]["substitutes"] = ["acme/none"]
    tree[PART]["evidence"]["substitutes"] = {"source": "src", "ref": "p1"}


def _reviewed(tree: Tree, state: str = "checked") -> None:
    part = tree[PART]
    part["datasheet"] = {"url": "https://x.test/d", "revision": "1",
                         "sha256": SHA}
    part["review"] = {"state": state, "by": "someone", "on": "2026-12-26",
                      "basis": "datasheet p3",
                      "facts_sha256": facts_sha256(part)}
    if state == "proven":
        part["review"]["measurement"] = "record 1"


def _model(tree: Tree, shape: str = "wyred_parts.shapes:Chip") -> None:
    tree[FOOT]["model"] = {"shape": shape, "args": {"length": 1.0, "left": [0, 1]}}
    tree[FOOT]["evidence"]["model"] = {"source": "src", "ref": "p1"}


def _stale(tree: Tree) -> None:
    _reviewed(tree)
    tree[PART]["pins"][0]["name"] = "VIN"


FAULTS: Dict[str, Callable[[Tree], None]] = {
    "JSON_INVALID": lambda t: t.update({"footprints/pkg/bad.json": "{"}),
    "DUPLICATE_KEY": lambda t: t.update(
        {"footprints/pkg/bad.json": '{"a": 1, "a": 2}'}),
    "NOT_CANONICAL": lambda t: t.update(
        {"footprints/pkg/bad.json": '{"a":1}'}),
    "UNEXPECTED_FILE": lambda t: t.update({"notes.txt": "hello"}),
    "SCHEMA_INVALID": lambda t: t[RES]["pins"][0].update(role="sideways"),
    "PATH_MISMATCH": _move,
    "UNKNOWN_MAKER": lambda t: t["makers.json"].clear(),
    "UNKNOWN_SOURCE": lambda t: t[PART]["evidence"]["pins"].update(
        source="nowhere"),
    "EVIDENCE_MISSING": lambda t: t[PART]["evidence"].pop("suppliers"),
    "UNKNOWN_FOOTPRINT": lambda t: t[PART].update(footprint="pkg/none"),
    "PIN_DUPLICATE": lambda t: t[PART]["pins"].append(
        {"number": "4", "name": "TAB2", "role": "passive", "no_pad": "same"}),
    "PAD_MISSING": lambda t: t[PART]["pins"][2].pop("no_pad"),
    "PAD_SHARED": lambda t: t[PART]["pins"].append(
        {"number": "5", "name": "X", "role": "signal", "pads": ["1"]}),
    "PAD_UNASSIGNED": lambda t: t[PART].pop("unused_pads"),
    "UNKNOWN_SUBSTITUTE": _substitute,
    "SUPPLIER_CODE_REUSED": _reuse_code,
    "REVIEW_STALE": _stale,
    "UNKNOWN_CONCEPT": lambda t: t[PART].update(kind="gizmo"),
    "CONCEPT_CYCLE": lambda t: t["concepts.json"]["part"].update(
        parents=["resistor"]),
    "MODEL_NOT_APPROVED": lambda t: _model(t, "wyred_parts.importer:Chip"),
    "GEOMETRY_MISSING": lambda t: t.pop(GEO),
    "GEOMETRY_PADS_DIFFER": lambda t: t[GEO]["pads"].pop(1),
    "GEOMETRY_INVALID": lambda t: t[GEO]["pads"][0].update(size=[0, 1]),
    "DRILL_OUTSIDE_PAD": lambda t: t[GEO]["pads"][2]["drill"].update(size=[3, 3]),
}


def test_codes() -> None:
    errors = run_tree(clean_tree())
    expect("codes: the clean tree is clean", not errors,
           "; ".join(map(str, errors)))
    expect("codes: every code has a fault", set(FAULTS) == set(check.CODES),
           str(set(FAULTS) ^ set(check.CODES)))
    for code, fault in FAULTS.items():
        tree = clean_tree()
        fault(tree)
        got = sorted({e.code for e in run_tree(tree)})
        expect("codes: %s" % code, got == [code], str(got))


def test_review() -> None:
    for state in ("checked", "proven"):
        tree = clean_tree()
        _reviewed(tree, state)
        errors = run_tree(tree)
        expect("review: %s record passes" % state, not errors,
               "; ".join(map(str, errors)))
    tree = clean_tree()
    _reviewed(tree)
    del tree[PART]["datasheet"]
    tree[PART]["review"]["facts_sha256"] = facts_sha256(tree[PART])
    got = sorted({e.code for e in run_tree(tree)})
    expect("review: checked needs a datasheet", got == ["SCHEMA_INVALID"],
           str(got))


def test_load() -> None:
    part = load().part("umw/xc6206p332mr")
    expect("load: find a part by id", part["mpn"] == "XC6206P332MR")
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("concepts", "makers", "sources"):
            (Path(tmp) / (name + ".json")).write_text("{}\n")
        (Path(tmp) / "stray.txt").write_text(json.dumps("x"))
        try:
            load(Path(tmp))
            refused = False
        except RecordError:
            refused = True
    expect("load: a faulty database is refused", refused)


VALUES = [("4R7", "ohm", "4.7ohm", 4.7), ("2m", "ohm", "2mohm", 0.002),
          ("2M", "ohm", "2meg", 2e6), ("360K", "ohm", "360k", 360e3),
          ("100", "ohm", "100ohm", 100.0), ("27p", "F", "27pF", 27e-12),
          ("2.2µF", "F", "2.2uF", 2.2e-6)]


def _board(value: str = "Thing", decided: bool = True) -> Any:
    comp = {"ref": "U1", "value": value, "footprint": "L:F", "pads": ["1"],
            "symbol": "S:Y", "pins": [
                {"number": "1", "name": "A", "role": "passive"}]}
    decision = {"refs": ["U1"], "value": "Thing", "kind": "part",
                "package": "X", "description": "d", "generic": "thing"}
    board = {"name": "b", "source": "s", "pcb": "p", "schematic": "s",
             "parts_list": "l", "decisions": [decision] if decided else []}
    harvest = {"components": [comp], "footprints": {
        "L:F": {"pads": ["1"], "pads_match_kicad_library": False}}}
    return board, harvest


def _importer() -> importer._Import:
    copy_ = {"board": "b", "ref": "p, footprint L:F", "drawings": [],
             "pads": [{"number": "1"}]}
    return importer._Import({}, {"L:F": [copy_]}, {"b": "s"})


def test_import() -> None:
    for text, unit, label, number in VALUES:
        got = importer.parse_value(text, unit)
        expect("import: %s -> %s" % (text, label),
               got[0] == label and abs(got[1] - number) <= 1e-9 * number,
               str(got))
    state = _importer()
    result = importer.run_board(state, *_board())
    expect("import: a decided part is recorded",
           result["parts"]["U1"]["part"] == "generic/part/x/thing", str(result))
    board, harvest = _board()
    try:
        importer.run_board(importer._Import({}, {}, {"b": "s"}), board, harvest)
        stopped = False
    except importer.ImportProblem:
        stopped = True
    expect("import: a footprint without geometry stops the import", stopped)
    for label, args in (("no decision", {"decided": False}),
                        ("changed value", {"value": "Other"})):
        try:
            importer.run_board(_importer(), *_board(**args))
            stopped = False
        except importer.ImportProblem:
            stopped = True
        expect("import: %s stops the import" % label, stopped)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        importer._write(root, state)
        path = root / "generics/part/x/thing.json"
        rec = json.loads(path.read_text(encoding="utf-8"))
        rec["description"] = "corrected by a reviewer"
        rec["review"]["state"] = "checked"
        path.write_text(canonical(rec), encoding="utf-8")
        _count, kept = importer._write(root, state)
        expect("import: a reviewed record is never overwritten",
               kept == ["generics/part/x/thing.json"]
               and path.read_text(encoding="utf-8") == canonical(rec))


RT9080 = "generic/ldo_regulator/sot-23-5/rt9080-33"
UMW, BUCK = "umw/xc6206p332mr", "ti/lmr16006xddcr"
TLV = "ti/tlv62569dbvr"
NEEDS = [
    ("voltage_regulator", {}, [RT9080, BUCK, TLV, UMW], []),
    ("ldo_regulator", {}, [RT9080, UMW], []),
    ("voltage_regulator", {"output_voltage": (3.3, 3.3)},
     [RT9080, UMW], [BUCK, TLV]),
    ("voltage_regulator", {"output_current": (0.2, None),
                           "input_voltage_max": (12.0, None)},
     [BUCK], [RT9080, UMW]),
    # 0.6 A is recorded and too small, so that buck is excluded, not unknown. The other's
    # output is set by resistors, so no output voltage is recorded for it.
    ("switching_regulator", {"output_current": (1.0, None),
                             "output_voltage": (5.0, 5.0)}, [], [TLV]),
]


def test_find() -> None:
    db = load()
    names = ["memory"]
    if importlib.util.find_spec("gyldan"):
        names.append("gyldan")
    else:
        print("SKIP find: gyldan is not installed for this Python; its backend "
              "was NOT tested")
    answers = {}
    for name in names:
        finder = find.open_finder(name, db)
        for kind, limits, matches, unknown in NEEDS:
            got = finder.by_need(kind, limits=limits)
            expect("find(%s): %s %s" % (name, kind, limits or ""),
                   got == find.Found(sorted(matches), sorted(unknown)), str(got))
        expect("find(%s): part of a number" % name,
               finder.by_number("RP20") == ["raspberry-pi/rp2040"])
        expect("find(%s): supplier code" % name,
               finder.by_code("lcsc", "C2040") == "raspberry-pi/rp2040"
               and finder.by_code("lcsc", "C204") is None)
        answers[name] = [
            (finder.by_need(kind),
             finder.by_need(kind, limits={"voltage_rating": (30.0, None)}),
             finder.by_need(kind, package="0603",
                            limits={"capacitance": (None, 1e-6)}))
            for kind in sorted(db.concepts)]
        everything = finder.by_need("part").matches
        expect("find(%s): every part is under \"part\"" % name,
               everything == sorted(db.parts()), str(len(everything)))
        if name == "gyldan":
            finder._backend.close()
    if len(names) > 1:
        expect("find: both backends agree on every concept",
               answers["memory"] == answers["gyldan"])


def test_models() -> None:
    tree = clean_tree()
    _model(tree)
    expect("models: a stated model is accepted", not run_tree(tree))
    tree[FOOT]["evidence"].pop("model")
    expect("models: its source is required",
           {e.code for e in run_tree(tree)} == {"EVIDENCE_MISSING"})
    for bad in ("os.system", "wyred_parts.shapes:chip", "a b:C"):
        tree = clean_tree()
        _model(tree, bad)
        expect("models: name %r is refused" % bad,
               "SCHEMA_INVALID" in {e.code for e in run_tree(tree)})
    with tempfile.TemporaryDirectory() as tmp:
        tree = clean_tree()
        _model(tree)
        state = _importer()
        plain = copy.deepcopy(tree[FOOT])
        del plain["model"], plain["evidence"]["model"]
        state.records[FOOT] = plain
        path = Path(tmp) / FOOT
        path.parent.mkdir(parents=True)
        path.write_text(canonical(tree[FOOT]), encoding="utf-8")
        importer._write(Path(tmp), state)
        kept = json.loads(path.read_text(encoding="utf-8"))
        expect("models: importing a board again keeps them", kept == tree[FOOT])
    db = load()
    token, own = "Resistor_SMD:R_0402_1005Metric", {"shape": "wyred_parts.shapes:Chip",
                                                    "args": {"length": 9}}
    ref = "generic/resistor/0402/10k"
    ref = ref if ref in db.parts() else next(iter(db.parts()))
    result = models.export(db, {"parts": {"R1": {"part": ref}, "TP1": {"part": None}}})
    expect("models: footprints are exported by library name",
           token in result["footprints"] and result["components"] == {})
    prints = db.by_id(layout.FOOTPRINT)
    names = models.source_names(prints)
    expect("models: a board made from source finds them by the record's own name",
           names["wyred:r_0402_1005metric"] == result["footprints"][token]
           == result["footprints"]["wyred:r_0402_1005metric"])
    lost = {link for link, rec in prints.items()
            if "model" in rec and "wyred:" + link.split("/")[-1] not in names}
    expect("models: footprints that share a name share a shape", not lost, str(sorted(lost)))
    twins = {"a/x": {"model": own}, "b/x": {"model": dict(own, args={})}, "a/y": {"model": own},
             "b/y": {}, "a/z": {"model": own}, "b/z": {"model": own}}
    expect("models: a name that could mean two shapes gets neither",
           models.source_names(twins) == {"wyred:z": own})
    for records in db.files.values():
        for rec in records.values():
            if rec is db.parts().get(ref):
                rec["model"] = own
    result = models.export(db, {"parts": {"R1": {"part": ref}}})
    expect("models: a part's own model is exported", result["components"] == {"R1": own})


def _pad(index: int, **change: Any) -> Callable[[Tree], None]:
    return lambda t: t[GEO]["pads"][index].update(change)


def _line(**change: Any) -> Callable[[Tree], None]:
    return lambda t: t[GEO]["drawings"][0].update(change)


ROUND = {"shape": "round", "size": [1, 1], "offset": [0, 0]}
SLOT = {"shape": "slot", "size": [1, 1.8], "offset": [0, 0]}
INVALID, DRILL, SCHEMA = "GEOMETRY_INVALID", "DRILL_OUTSIDE_PAD", "SCHEMA_INVALID"
BAD_GEOMETRY: List[Any] = [
    ("a negative size", INVALID, _pad(0, size=[1, -1])),
    ("a size that is not a number", INVALID, _pad(0, size=[1, float("nan")])),
    ("an egg-shaped circle", INVALID, _pad(2, size=[2, 3])),
    ("roundrect without a corner", INVALID, _pad(0, shape="roundrect")),
    ("a corner over one half", INVALID, _pad(0, shape="roundrect", corner_ratio=0.6)),
    ("custom without polygons", INVALID, _pad(0, shape="custom")),
    ("a surface pad with a drill", INVALID, _pad(0, drill=ROUND)),
    ("a through pad without a drill", INVALID, lambda t: t[GEO]["pads"][2].pop("drill")),
    ("a plated hole without copper", INVALID, lambda t: t[GEO]["pads"][2].pop("copper")),
    ("a drill of no size", INVALID, _pad(2, drill={**ROUND, "size": [0, 0]})),
    ("a round drill that is not", INVALID, _pad(2, drill={**ROUND, "size": [1, 0.5]})),
    ("a pad on no layer", INVALID, lambda t: [
        t[GEO]["pads"][0].pop(key) for key in ("copper", "mask", "paste")]),
    ("a line of one point", INVALID, _line(points=[[0, 0]])),
    ("a circle without a centre", INVALID, _line(kind="circle")),
    ("a negative width", INVALID, _line(width=-1)),
    ("a drill off to one side", DRILL, _pad(2, drill={**ROUND, "offset": [0.6, 0]})),
    ("a slot in a pad too short", DRILL, _pad(2, drill={**SLOT, "size": [1, 2.2]})),
    # Inside the 2 x 2 square, but outside the circle.
    ("a drill in the missing corner", DRILL,
     _pad(2, drill={**ROUND, "size": [0.4, 0.4], "offset": [0.75, 0.75]})),
    ("an unknown field", SCHEMA, _pad(0, colour="red")),
    ("an unknown shape", SCHEMA, _pad(0, shape="star")),
    ("an unknown layer", SCHEMA, _line(layer="F.SilkS")),
    ("a missing drawings list", SCHEMA, lambda t: t[GEO].pop("drawings")),
    ("a pad the record does not list", "GEOMETRY_PADS_DIFFER", _pad(0, number="9")),
    ("geometry without a record", "UNEXPECTED_FILE",
     lambda t: t.update({"footprints/pkg/four.geometry.json": t[GEO]})),
    ("no source for the geometry", "EVIDENCE_MISSING",
     lambda t: t[FOOT]["evidence"].pop("geometry")),
]


def test_geometry() -> None:
    for label, code, fault in BAD_GEOMETRY:
        tree = clean_tree()
        fault(tree)
        got = sorted({e.code for e in run_tree(tree)})
        expect("geometry: %s is refused" % label, got == [code], str(got))
    for label, fault in (
            ("a slot that just fits", _pad(2, drill={**SLOT, "size": [1, 2]})),
            ("a bare hole", _pad(2, kind="hole", drill={**ROUND, "size": [2, 2]}))):
        tree = clean_tree()
        fault(tree)
        errors = run_tree(tree)
        expect("geometry: %s is accepted" % label, not errors, str(errors))
    tree = clean_tree()
    foot, facts = tree[FOOT], {**tree[FOOT], "geometry": tree[GEO]}
    foot["review"] = {"state": "checked", "by": "x", "on": "2026-12-26",
                      "basis": "b", "facts_sha256": facts_sha256(facts)}
    expect("geometry: a review covers it", not run_tree(tree))
    tree[GEO]["pads"][0]["at"] = [-2.1, 0]
    got = sorted({e.code for e in run_tree(tree)})
    expect("geometry: moving a pad makes the review stale",
           got == ["REVIEW_STALE"], str(got))
    pads = clean_tree()[GEO]["pads"]
    moved = copy.deepcopy(pads)
    moved[0]["at"][0] += 0.0005
    expect("geometry: rounding is not a difference", not shapes.compare(pads, moved))
    moved[0]["size"] = [1, 3]
    expect("geometry: a different size is reported",
           shapes.compare(pads, moved) == ["size of 1: [1, 2] here, [1, 3] there"])
    found = load().by_id(layout.FOOTPRINT)
    with_shape = [rec for rec in found.values()
                  if rec["geometry"]["pads"] or rec["geometry"]["drawings"]]
    # The one empty footprint is a placeholder on the MPPT board.
    expect("geometry: all 89 footprints have it, one of them empty",
           (len(found), len(with_shape)) == (89, 88),
           "%d, %d" % (len(found), len(with_shape)))


def test_boards() -> None:
    parts = load().parts()
    footprints = load().by_id(layout.FOOTPRINT)
    for path in sorted((REPO / "imports").glob("*.map.json")):
        items = json.loads(path.read_text(encoding="utf-8"))["parts"]
        bad = [ref for ref, item in items.items()
               if item["footprint"] not in footprints
               or (item["part"] not in parts if item["part"]
                   else not (item.get("why") or item.get("undecided")))]
        expect("boards: %s (%d references)" % (path.name, len(items)),
               bool(items) and not bad, str(bad))


# Table 3-1 of each datasheet (C5 v1.3, S31 v0.5), read from the table itself and not from
# the records: every pin's name, then its number.
_C5 = """GND 1, 3V3 2, EN 3, IO2 4, IO3 5, IO0 6, IO1 7, IO6 8, IO7 9, IO8 10, IO9 11,
IO10 12, IO13 13, IO14 14, IO28 15, IO5 16, IO4 17, IO27 18, NC/IO15 19, NC 20, IO23 21,
NC 22, IO24 23, RX0 24, TX0 25, IO25 26, IO26 27, GND 28, EPAD 29"""
_S31 = """GND 1, 3V3 2, EN 3, IO2 4, IO3 5, IO4 6, IO5 7, IO0 8, IO1 9, IO6 10, IO7 11,
IO35 12, IO33 13, IO34 14, IO20 15, IO21 16, IO22 17, IO23 18, IO24 19, IO25 20, IO36 21,
IO37 22, IO38 23, IO39 24, IO40 25, IO60 26, IO61 27, IO42 28, IO43 29, IO44 30, IO45 31,
IO46 32, IO47 33, IO54 34, IO55 35, RX0 36, TX0 37, IO56 38, IO57 39, GND 40, GND 41,
IO8 42, IO9 43, IO10 44, IO11 45, IO12 46, IO13 47, IO14 48, IO15 49, IO16 50, IO17 51,
IO18 52, IO19 53, DM 54, DP 55, IO48 56, IO49 57, IO50 58, IO51 59, IO52 60, IO53 61"""


def test_modules() -> None:
    parts, prints = load().parts(), load().by_id(layout.FOOTPRINT)
    for name, link, table in (("esp32-c5-wroom-1-n8r8", "esp32-c5-wroom-1", _C5),
                              ("esp32-s31-wroom-1-n16r8v", "esp32-s31-wroom-1", _S31)):
        want = {n: a for a, n in (row.split() for row in table.split(","))}
        have = {p["number"]: p["name"] for p in parts["espressif/" + name]["pins"]}
        expect("modules: %s has the datasheet's %d pins" % (link, len(want)), have == want)
        shape = prints["espressif/" + link]["geometry"]
        at: Dict[str, List[List[float]]] = {}
        for p in shape["pads"]:
            if p["kind"] == "smd":
                at.setdefault(p["number"], []).append(p["at"])
        outline = next(d for d in shape["drawings"]
                       if d["layer"] == "front_fab" and d["kind"] == "polygon")["points"]
        left, low = (min(q[k] for q in outline) for k in (0, 1))
        width, top = (max(q[k] for q in outline) for k in (0, 1))

        def far(a: str, b: str, k: int) -> float:
            return round(abs(at[a][0][k] - at[b][0][k]), 4)

        c5 = link == "esp32-c5-wroom-1"
        ground = "29" if c5 else "41"
        middle = [sum(q[k] for q in at[ground]) / 9 for k in (0, 1)]
        found = [round(width - left, 4), round(top - low, 4), round(top - at["1"][0][1], 4),
                 far("1", "14", 1), far("1", "2", 1), len(at[ground]),
                 round(middle[0] - left, 4), round(middle[1] - low, 4)]
        if c5:                                          # figure 11-1
            stated = [18, 27.5, 7.99, 16.51, 1.27, 9, 9.8298, 10.922]
            found += [far("1", "28", 0), far("15", "28", 1), far("14", "15", 1)]
            stated += [17.5, 16.51, 0]
        else:                                           # figure 11-1
            stated = [18, 25.5, 7.49, 16.51, 1.27, 9, 7.5, 10.29]
            found += [far("1", "40", 0), far("27", "40", 1), far("14", "27", 1),
                      far("15", "26", 0), round(at["15"][0][0] - left, 4), far("42", "49", 0),
                      far("50", "55", 1), far("50", "61", 0), far("56", "61", 1),
                      round(at["42"][0][1] - middle[1], 4)]
            stated += [17.5, 16.51, 0, 13.97, 2.015, 5.6, 4, 5.2, 4, 2.6]
        expect("modules: %s pads stand where the drawing says" % link, found == stated,
               "%s, not %s" % (found, stated))


def main() -> int:
    for test in (test_fence, test_layout, test_shipped, test_codes,
                 test_review, test_load, test_import, test_find, test_models,
                 test_geometry, test_boards, test_modules):
        test()
    print("RESULT: %s (%d failure(s))"
          % ("FAIL" if FAILURES else "PASS", len(FAILURES)))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
