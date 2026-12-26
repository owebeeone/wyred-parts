"""The default index: a plain scan, with no dependencies."""

from __future__ import annotations

from typing import Any, Dict, FrozenSet, List, Mapping, Optional

from .find import Range


class MemoryBackend:
    def __init__(self, rows: List[Dict[str, Any]]) -> None:
        self._rows = rows

    def by_number(self, text: str) -> List[str]:
        return [r["id"] for r in self._rows if text in r["number"]]

    def by_code(self, supplier: str, code: str) -> List[str]:
        want = "%s:%s" % (supplier, code)
        return [r["id"] for r in self._rows if want in r["codes"]]

    def _fits(self, kinds: FrozenSet[str], package: Optional[str],
              limits: Mapping[str, Range]) -> List[Dict[str, Any]]:
        """Right kind and package, and no recorded limit is out of range."""
        out = []
        for row in self._rows:
            if row["kind"] not in kinds or package not in (None, row["package"]):
                continue
            have = row["limits"]
            if all((low is None or have[name] >= low)
                   and (high is None or have[name] <= high)
                   for name, (low, high) in limits.items() if name in have):
                out.append(row)
        return out

    def matching(self, kinds: FrozenSet[str], package: Optional[str],
                 limits: Mapping[str, Range]) -> List[str]:
        return [r["id"] for r in self._fits(kinds, package, limits)
                if all(name in r["limits"] for name in limits)]

    def unstated(self, kinds: FrozenSet[str], package: Optional[str],
                 limits: Mapping[str, Range]) -> List[str]:
        return [r["id"] for r in self._fits(kinds, package, limits)
                if not all(name in r["limits"] for name in limits)]


def build(rows: List[Dict[str, Any]]) -> MemoryBackend:
    return MemoryBackend(rows)
