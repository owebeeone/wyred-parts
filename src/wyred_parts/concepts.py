"""The concept graph: what kinds of part exist, and which are kinds of which.

Each concept lists its broader concepts, so an LDO is a linear regulator, which
is a voltage regulator. A concept may have several parents. It holds only "what
the part is"; variants such as output voltage are limits on the part, and
preferences ("for 3.3 V use an LDO") do not belong here.
"""

from __future__ import annotations

from typing import Any, Dict, List, Set, Tuple


def problems(graph: Dict[str, Any]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    done: Set[str] = set()

    def visit(node: str, trail: Tuple[str, ...]) -> None:
        if node in trail:
            out.append(("CONCEPT_CYCLE", " -> ".join(trail + (node,))))
            return
        if node in done:
            return
        for parent in graph[node]["parents"]:
            if parent in graph:
                visit(parent, trail + (node,))
            else:
                out.append(("UNKNOWN_CONCEPT", "%s has parent %s"
                            % (node, parent)))
        done.add(node)

    for name in sorted(graph):
        visit(name, ())
    return out


def descendants(graph: Dict[str, Any], node: str) -> Set[str]:
    """The concept itself and everything that is a kind of it."""
    if node not in graph:
        raise KeyError(node)
    children: Dict[str, List[str]] = {}
    for name, item in graph.items():
        for parent in item["parents"]:
            children.setdefault(parent, []).append(name)
    found: Set[str] = set()
    todo = [node]
    while todo:
        name = todo.pop()
        if name not in found:
            found.add(name)
            todo += children.get(name, [])
    return found
