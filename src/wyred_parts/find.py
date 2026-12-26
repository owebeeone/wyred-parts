"""Find parts: the one interface the rest of wyred uses.

    python3 -m wyred_parts.find --kind voltage_regulator \\
        --range output_voltage=3.3:3.3 --range output_current=0.2: \\
        [--backend memory|gyldan]

Questions are asked in wyred's terms: a part number, a supplier code, a kind of
part, a need. Answers are part ids. A backend is only an index built from the
files, so replacing one means writing one class with the four methods of
``Backend``. No backend's own types or query language leave its module.
"""

from __future__ import annotations

import argparse
import importlib
import sys
from dataclasses import dataclass, field
from typing import (Any, Dict, FrozenSet, List, Mapping, Optional, Protocol,
                    Tuple)

from . import concepts
from .store import Database, load

#: inclusive (lowest, highest); None leaves that side open
Range = Tuple[Optional[float], Optional[float]]


class Backend(Protocol):
    """An index over the parts. Kinds arrive already expanded, so a backend
    needs no knowledge of the concept graph. All results are part ids."""

    def by_number(self, text: str) -> List[str]:
        """Parts whose number or value contains the lower-case text."""

    def by_code(self, supplier: str, code: str) -> List[str]: ...

    def matching(self, kinds: FrozenSet[str], package: Optional[str],
                 limits: Mapping[str, Range]) -> List[str]:
        """Parts of these kinds whose recorded limits are all in range."""

    def unstated(self, kinds: FrozenSet[str], package: Optional[str],
                 limits: Mapping[str, Range]) -> List[str]:
        """Parts that lack at least one of these limits, and whose recorded
        ones are in range."""


@dataclass(frozen=True)
class Found:
    matches: List[str]
    #: could fit, but a limit asked about is not recorded. Never dropped
    #: silently, because "not recorded" does not mean "does not fit".
    unknown: List[str] = field(default_factory=list)


class Finder:
    def __init__(self, db: Database, backend: Backend) -> None:
        self._db = db
        self._backend = backend

    def by_number(self, text: str) -> List[str]:
        return sorted(self._backend.by_number(text.lower()))

    def by_code(self, supplier: str, code: str) -> Optional[str]:
        found = self._backend.by_code(supplier, code)
        return found[0] if found else None

    def by_need(self, kind: str, *, package: Optional[str] = None,
                limits: Optional[Mapping[str, Range]] = None) -> Found:
        """Any part that is a ``kind``, including every narrower kind."""
        kinds = frozenset(concepts.descendants(self._db.concepts, kind))
        limits = dict(limits or {})
        return Found(
            sorted(self._backend.matching(kinds, package, limits)),
            sorted(self._backend.unstated(kinds, package, limits))
            if limits else [])


def index_rows(db: Database) -> List[Dict[str, Any]]:
    """What a backend stores for each part."""
    rows = []
    for part_id, rec in sorted(db.parts().items()):
        rows.append({
            "id": part_id,
            "number": (rec.get("mpn") or rec["value"]).lower(),
            "kind": rec["kind"],
            "package": rec["package"],
            "limits": {item["name"]: item["value"]
                       for item in rec.get("limits", [])},
            "codes": ["%s:%s" % (item["supplier"], item["code"])
                      for item in rec.get("suppliers", [])],
        })
    return rows


#: name -> module holding a ``build(rows)`` function that returns a Backend
BACKENDS = {"memory": "wyred_parts.backend_memory",
            "gyldan": "wyred_parts.backend_gyldan"}


def open_finder(backend: str = "memory",
                db: Optional[Database] = None) -> Finder:
    db = db or load()
    module = importlib.import_module(BACKENDS[backend])
    return Finder(db, module.build(index_rows(db)))


def _range(text: str) -> Tuple[str, Range]:
    name, _, span = text.partition("=")
    low, colon, high = span.partition(":")
    if not name or not colon:
        raise argparse.ArgumentTypeError("use NAME=LOW:HIGH, either side empty")
    try:
        return name, (float(low) if low else None,
                      float(high) if high else None)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m wyred_parts.find")
    ap.add_argument("--backend", choices=sorted(BACKENDS), default="memory")
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--kind")
    what.add_argument("--number")
    what.add_argument("--code", metavar="SUPPLIER:CODE")
    ap.add_argument("--package")
    ap.add_argument("--range", type=_range, action="append", default=[],
                    metavar="NAME=LOW:HIGH")
    args = ap.parse_args(argv)
    if not args.kind and (args.package or args.range):
        ap.error("--package and --range need --kind")
    finder = open_finder(args.backend)
    if args.number:
        found = Found(finder.by_number(args.number))
    elif args.code:
        part = finder.by_code(*args.code.split(":", 1))
        found = Found([part] if part else [])
    else:
        try:
            found = finder.by_need(args.kind, package=args.package,
                                   limits=dict(args.range))
        except KeyError:
            ap.error("no concept called %s in concepts.json" % args.kind)
    for part in found.matches:
        print(part)
    for part in found.unknown:
        print("%s  (not all of these limits are recorded)" % part)
    return 0 if found.matches or found.unknown else 1


if __name__ == "__main__":
    sys.exit(main())
