"""An index held in GyldanDB. The only module that imports gyldan.

Throwaway by design: it is rebuilt from the files into a temporary directory
each time. Two shapes work around gaps in gyldan 0.0.0a15, recorded in
dev-docs/GyldanGapsFromWyredParts.md: supplier codes are "supplier:code" text
because graph queries do not follow lists of references, and kinds arrive
already expanded for the same reason.
"""

from __future__ import annotations

import tempfile
from typing import Any, Dict, FrozenSet, List, Mapping, Optional

from gyldan import ObjectHandle, QueryKey, concept, concept_property, query
from gyldan_shared import Catalog

from .find import Range

_BATCH = 50  # one very large transaction is slower than several small ones


@concept
class IndexedPart:
    id: str = concept_property(required=True)
    number: str = concept_property(required=True)
    kind: str = concept_property(required=True)
    package: str = concept_property(required=True)
    codes: list[str]
    limits: dict[QueryKey, float]


class GyldanBackend:
    def __init__(self, rows: List[Dict[str, Any]]) -> None:
        self._folder = tempfile.TemporaryDirectory(prefix="wyred_parts_")
        self._db = Catalog(self._folder.name).create("parts")
        objects = ObjectHandle(self._db.get_handle("main"))
        with objects.transaction():
            objects.define(IndexedPart)
        for start in range(0, len(rows), _BATCH):
            with objects.transaction():
                for row in rows[start:start + _BATCH]:
                    part = objects.create(
                        "IndexedPart", id=row["id"], number=row["number"],
                        kind=row["kind"], package=row["package"])
                    part.codes = row["codes"]
                    part.limits = {QueryKey(name): value for name, value
                                   in row["limits"].items()}
        self._parts = query(objects.get_class("IndexedPart"))

    def close(self) -> None:
        self._db.close()
        self._folder.cleanup()

    def _ids(self, condition: Any) -> List[str]:
        return [part.id for part in self._parts.where(condition)]

    def by_number(self, text: str) -> List[str]:
        return self._ids(self._parts.number.contains(text))

    def by_code(self, supplier: str, code: str) -> List[str]:
        return self._ids(self._parts.codes.contains("%s:%s" % (supplier, code)))

    def _base(self, kinds: FrozenSet[str], package: Optional[str]) -> Any:
        condition = self._parts.kind.is_in(sorted(kinds))
        if package is not None:
            condition &= self._parts.package == package
        return condition

    def _in_range(self, name: str, span: Range) -> Any:
        value = self._parts.limits[name]
        low, high = span
        condition = value.exists()
        if low is not None:
            condition &= value >= low
        if high is not None:
            condition &= value <= high
        return condition

    def matching(self, kinds: FrozenSet[str], package: Optional[str],
                 limits: Mapping[str, Range]) -> List[str]:
        condition = self._base(kinds, package)
        for name, span in limits.items():
            condition &= self._in_range(name, span)
        return self._ids(condition)

    def unstated(self, kinds: FrozenSet[str], package: Optional[str],
                 limits: Mapping[str, Range]) -> List[str]:
        condition = self._base(kinds, package)
        for name, span in limits.items():
            condition &= (self._parts.limits[name].missing()
                          | self._in_range(name, span))
        complete = set(self.matching(kinds, package, limits))
        return [part for part in self._ids(condition) if part not in complete]


def build(rows: List[Dict[str, Any]]) -> GyldanBackend:
    return GyldanBackend(rows)
