#!/usr/bin/env python3
"""Export which AnchorSCAD model each footprint and part uses.

    python3 -m wyred_parts.models --out part-models.json [--map imports/BOARD.map.json]

``footprints`` is keyed by the library name a board file uses, so one export serves
every board. ``components`` is filled from ``--map``, for parts whose own model
replaces their footprint's.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import layout
from .check import SetupError
from .store import DEFAULT_DB, Database, RecordError, canonical, load

FORMAT = "wyred.part-models/1"


def export(db: Database, board_map: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    footprints = {rec["token"]: rec["model"]
                  for rec in db.by_id(layout.FOOTPRINT).values() if "model" in rec}
    parts, components = db.parts(), {}
    for ref, item in (board_map or {}).get("parts", {}).items():
        model = parts[item["part"]].get("model") if item["part"] else None
        if model:
            components[ref] = model
    return {"format": FORMAT, "footprints": footprints, "components": components}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m wyred_parts.models")
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--map", type=Path, help="a board's reference-to-part map")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    try:
        board = json.loads(args.map.read_text(encoding="utf-8")) if args.map else None
        result = export(load(args.db), board)
        args.out.write_text(canonical(result), encoding="utf-8")
    except (SetupError, RecordError, OSError, ValueError, KeyError) as exc:
        print("wyred_parts.models: %s" % exc, file=sys.stderr)
        return 1
    print("wyred_parts.models: %d footprint and %d part models"
          % (len(result["footprints"]), len(result["components"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
