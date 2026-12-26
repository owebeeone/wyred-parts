"""Read the database from disk. Strict: a malformed file is an error, never a
silently missing part."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Tuple

from . import layout

DEFAULT_DB = Path(__file__).resolve().parents[2] / "db"
REGISTRIES = ("concepts", "makers", "sources")
#: A footprint's geometry is kept beside its record, so that the record stays short.
GEOMETRY_SUFFIX = ".geometry.json"


class RecordError(Exception):
    """One finding: ``code`` is stable vocabulary, ``path`` is db-relative."""

    def __init__(self, code: str, path: str, msg: str) -> None:
        super().__init__("%s %s: %s" % (code, path, msg))
        self.code = code
        self.path = path
        self.msg = msg


def canonical(obj: Any) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def canonical_for(rel: str, obj: Any) -> str:
    """The one accepted spelling of a file. Geometry has one pad or drawing per
    line; two-space JSON would spread each pad over twenty."""
    if not (rel.endswith(GEOMETRY_SUFFIX) and isinstance(obj, dict)):
        return canonical(obj)
    parts = []
    for key, val in sorted(obj.items()):
        lines = [json.dumps(item, sort_keys=True, ensure_ascii=False)
                 for item in (val if isinstance(val, list) else [])]
        parts.append("  %s: %s" % (json.dumps(key), (
            "[\n    %s\n  ]" % ",\n    ".join(lines)) if lines else
            json.dumps(val, sort_keys=True, ensure_ascii=False)))
    return "{\n%s\n}\n" % ",\n".join(parts) if parts else "{}\n"


def geometry_path(rel: str) -> str:
    """Where the geometry of the footprint record at ``rel`` is kept."""
    return rel[:-len(".json")] + GEOMETRY_SUFFIX


def facts_sha256(rec: Dict[str, Any]) -> str:
    """Hash of everything a reviewer signs off: the record minus its review."""
    facts = {key: val for key, val in rec.items() if key != "review"}
    return hashlib.sha256(canonical(facts).encode("utf-8")).hexdigest()


def _no_duplicates(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, val in pairs:
        if key in out:
            raise KeyError(key)
        out[key] = val
    return out


def read_json(path: Path, rel: str) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
        obj = json.loads(text, object_pairs_hook=_no_duplicates)
    except KeyError as exc:
        raise RecordError("DUPLICATE_KEY", rel, "key %s appears twice" % exc)
    except ValueError as exc:
        raise RecordError("JSON_INVALID", rel, str(exc))
    if text != canonical_for(rel, obj):
        raise RecordError(
            "NOT_CANONICAL", rel,
            "rewrite in the agreed layout (check --format)")
    return obj


@dataclass
class Database:
    root: Path
    concepts: Dict[str, Any] = field(default_factory=dict)
    makers: Dict[str, Any] = field(default_factory=dict)
    sources: Dict[str, Any] = field(default_factory=dict)
    #: record type -> db-relative path -> record
    files: Dict[str, Dict[str, Dict[str, Any]]] = field(default_factory=dict)

    def by_id(self, rtype: str) -> Dict[str, Dict[str, Any]]:
        return {layout.record_id(rtype, rec): rec
                for rec in self.files.get(rtype, {}).values()}

    def parts(self) -> Dict[str, Dict[str, Any]]:
        """Every component and generic, by id."""
        return {**self.by_id(layout.COMPONENT), **self.by_id(layout.GENERIC)}

    def part(self, part_id: str) -> Dict[str, Any]:
        """A component or generic by id. KeyError when absent."""
        rtype = (layout.GENERIC if part_id.startswith("generic/")
                 else layout.COMPONENT)
        return self.by_id(rtype)[part_id]


def scan(root: Path) -> Tuple[Database, List[RecordError]]:
    """Load every file, collecting problems instead of stopping at the first.
    Files that cannot be parsed are absent from the result and reported. A
    footprint's geometry becomes the record's "geometry", so a review covers it."""
    db = Database(root=root)
    errors: List[RecordError] = []
    shapes: Dict[str, Any] = {}
    by_folder = {folder: rtype for rtype, folder in layout.FOLDERS.items()}
    for rtype in layout.FOLDERS:
        db.files[rtype] = {}
    for path in sorted(root.rglob("*")):
        if path.is_dir() or path.name == ".DS_Store":
            continue
        rel = path.relative_to(root).as_posix()
        top = rel.split("/", 1)[0]
        registry = rel[:-len(".json")] if rel.endswith(".json") else ""
        if registry not in REGISTRIES and (
                top not in by_folder or path.suffix != ".json"):
            errors.append(RecordError(
                "UNEXPECTED_FILE", rel, "not a registry or a record"))
            continue
        try:
            obj = read_json(path, rel)
        except RecordError as exc:
            errors.append(exc)
            continue
        if rel.endswith(GEOMETRY_SUFFIX):
            shapes[rel] = obj
        elif registry in REGISTRIES:
            setattr(db, registry, obj)
        else:
            db.files[by_folder[top]][rel] = obj
    for rel, rec in db.files[layout.FOOTPRINT].items():
        if geometry_path(rel) in shapes:
            rec["geometry"] = shapes.pop(geometry_path(rel))
    for rel in shapes:
        errors.append(RecordError("UNEXPECTED_FILE", rel,
                                  "geometry without a footprint record"))
    return db, errors


def load(root: Path = DEFAULT_DB) -> Database:
    """The database for a consumer: fully checked, or an exception."""
    from .check import check_tree
    db, errors = check_tree(root)
    if errors:
        raise errors[0]
    return db
