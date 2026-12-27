# The parts database

One JSON file per part under `db/`. Design and reasoning:
`dev-docs/WyredPartsDatabaseDesign.md` in the workspace root. The schemas in
`schemas/` define the exact fields.

```text
PYTHONPATH=src python3 -m wyred_parts.check               # check everything
PYTHONPATH=src python3 -m wyred_parts.check --format      # tidy formatting first
PYTHONPATH=src python3 -m wyred_parts.check --facts-hash umw/xc6206p332mr
python3 tests/run_tests.py                                # acceptance tests
```

Exit status: 0 clean, 1 problems found, 2 the check could not run. It needs a
sibling `wyred-contract` checkout, or `WYRED_CONTRACT_SRC`.

## Finding a part

```text
python3 -m wyred_parts.find --kind voltage_regulator --range output_voltage=3.3:3.3
python3 -m wyred_parts.find --number 2040
python3 -m wyred_parts.find --code lcsc:C2040
```

`--kind` includes every narrower kind. A range is `LOW:HIGH`; leave a side empty to
keep it open. `--backend gyldan` uses GyldanDB, which must be installed for that
Python (3.14, `gyldan==0.0.0a15`). The default needs nothing.

## Importing a board

Harvest it with `python3 -m wyred_kicad.harvest` (in `wyred-kicad`) into
`build/harvest/<board>.json`, write decisions in `imports/<board>.json`, add its
name to `imports/boards.json`, then run `python3 -m wyred_parts.importer`.

A parts list may name a supplier code without a maker. Look the code up and record what it
really is: a decision's `identity` can cite another source, as `{"source": .., "ref": ..}`,
and its `datasheet` is copied into the record. Do not infer the maker from a footprint name or a part number.
Two of this board's makers were wrong because of that.

The importer also needs `build/harvest/geometry.json`, the shapes of every footprint.
Run this in `wyred-kicad` for all boards at once, because each run replaces the file:

```text
python3 -m wyred_kicad.footprint_geometry --out ../wyred-parts/build/harvest/geometry.json \
  --board easyduino-rp2040 ../third-party/easyduino \
      "Raspberry Pi Pico 2040/Easyduino_RP2040.kicad_pcb" \
      "Raspberry Pi Pico 2040/RP2040.pretty" \
      "Raspberry Pi Pico 2040/RP2040.pretty/rp2040_lib.pretty" \
  --board watchy ../third-party/watchy Watchy.kicad_pcb revisions/v1.5/Watchy.pretty \
  --board mppt-2420-hc ../third-party/libre-solar-mppt-2420-hc kicad/mppt-2420-hc.kicad_pcb \
  --also Capacitor_SMD:C_0805_2012Metric --also Resistor_SMD:R_0603_1608Metric \
  --also Resistor_SMD:R_1206_3216Metric
```

`--also` names standard footprints that the importer chooses but no board uses. If one is
missing, the importer stops and names it. A board's `unnumbered_holes` decision lists
numbers that the board gives to unplated holes, which are not pads.

`build/` is git-ignored on purpose: extracted footprints carry the board's licence.

## Adding a part

1. Write the record anywhere under the right top folder, with
   `"review": {"state": "imported"}`. A footprint also needs its geometry file.
2. Run the check. `PATH_MISMATCH` says where the file belongs.
3. Add any new manufacturer or source to `makers.json` or `sources.json`.

To mark it `checked`, compare it with the datasheet, record the datasheet's link,
revision and hash, then store the value from `--facts-hash` in the review. The
reviewer should not be the person or agent that wrote the record.

## Footprint geometry

`<name>.json` says what a footprint is, and `<name>.geometry.json` beside it holds its
shapes, one pad or drawing per line. `store.load` joins them: the shapes become the
record's `geometry`, so a review covers both and moving a pad makes the review stale.

Lengths are in mm, x to the right, y **up**, angles in degrees anticlockwise, and the
origin is the footprint's own. "Front" is the side the part sits on. The exact fields are
in `schemas/geometry.schema.json`. Points that are easy to get wrong:

- Every pad is listed, also repeated ones and ones without a number (`""`).
- `size`, `drill.offset` and `polygons` are measured before the pad is turned by `angle`.
- An unplated `hole` may still name copper. The hole removes it all, but it decides
  whether the board's mask margin applies to the pad. Copy it as it is.
- `mask_margin`, `clearance`, `plane` and similar fields appear only when the footprint
  states them. Without them the board decides.
- In texts, `{reference}` and `{value}` stand for the part's own. `size` is one letter,
  `align` appears only when the text is not centred, and `upright` means that the text
  turns by 180 degrees wherever it would read upside down. Hidden texts are left out.
- Trapezoid and chamfered pads are not supported yet. No footprint here has one.

`differences` lists other copies of the same footprint, on a board or in a board's own
library, whose **pads** are not the same. "Here" is this file. Drawings are not compared.
The copy that `evidence` cites is the one used. A board remade from these files therefore
has KiCad's current pads, not always the original board's.

`wyred-kicad/tests/run_footprint_geometry_tests.py` rebuilds every footprint from these
files and measures the area in which it differs from the original.

## 3D models

A footprint can name the AnchorSCAD shape that draws it. A component or generic part
can name its own, which then replaces its footprint's:

```json
"model": {"shape": "wyred_parts.shapes:ChipResistor", "args": {"length": 1.0, "width": 0.5}}
```

The shapes are in `src/wyred_parts/shapes.py`, the only module that needs AnchorSCAD
(`wyred-parts[shapes]`, Python 3.12 or later). Reuse one with other sizes, or add a class.

Chips have a class for each kind (`ChipResistor`, `ChipCapacitor` and so on), so that they
look different. A shape with a `detail` field is told how much to draw: `simple` or `full`.

Add `evidence.model` saying where the size came from. The shape's origin is the
footprint's origin on the board surface, z away from the board, y up seen from above.
If KiCad shows another part's model on a footprint, give that model's size as
`kicad_stand_in` (x0, y0, z0, x1, y1, z1). The shape then replaces it, but only while KiCad's
size is exactly that one; any other size is compared as usual.
The check reads the name without running it. `wyred-3d` compares the real shape with
KiCad's when it generates a board that has KiCad's models. A board made from wyred source
names a footprint without its folder, so footprints with the same file name must have the
same shape; a test checks this. Importing a board again keeps models.

`python3 -m wyred_parts.models --out FILE [--map imports/BOARD.map.json]` exports them.

## Finding codes

| Code | Meaning |
|---|---|
| `JSON_INVALID`, `DUPLICATE_KEY`, `NOT_CANONICAL` | The file cannot be read safely, repeats a key, or needs `--format` |
| `UNEXPECTED_FILE` | Something under `db/` is not a record |
| `SCHEMA_INVALID` | A field is missing, unknown or the wrong type |
| `PATH_MISMATCH` | The file is not where its contents say it belongs |
| `UNKNOWN_MAKER`, `UNKNOWN_SOURCE`, `UNKNOWN_FOOTPRINT`, `UNKNOWN_SUBSTITUTE` | A reference points to nothing |
| `EVIDENCE_MISSING` | A section does not say where it came from |
| `PIN_DUPLICATE` | A pin number is listed twice |
| `PAD_MISSING` | A pin needs a pad that the footprint does not have |
| `PAD_SHARED` | Two pins claim one pad |
| `PAD_UNASSIGNED` | A pad has no pin and is not in `unused_pads` |
| `SUPPLIER_CODE_REUSED` | Two parts claim one supplier code |
| `UNKNOWN_CONCEPT` | A kind, or a concept's parent, is not in `concepts.json` |
| `CONCEPT_CYCLE` | A concept is, indirectly, a kind of itself |
| `MODEL_NOT_APPROVED` | A 3D model comes from a module that is not in `SHAPE_MODULES` (`layout.py`) |
| `GEOMETRY_MISSING` | A footprint has no geometry file |
| `GEOMETRY_PADS_DIFFER` | The pad numbers in the record and in the geometry are not the same |
| `GEOMETRY_INVALID` | A size is not above zero, or a pad's or drawing's fields do not go together |
| `DRILL_OUTSIDE_PAD` | A drill is not completely inside its pad |
| `REVIEW_STALE` | The record changed after it was reviewed |
