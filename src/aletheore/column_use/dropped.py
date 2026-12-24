"""Which database columns a change drops or renames, read from the migrations it adds."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from aletheore.diff_symbols import FileChange
from aletheore.orm_migrations import (
    alembic_events_from_source,
    django_events_from_source,
    laravel_events_from_source,
    looks_like_django_migration,
    rails_events_from_source,
)
from aletheore.scanner.detect import _detect_migration_directories
from aletheore.schema_map import sql_events_from_text

_READ = (".py", ".rb", ".php", ".sql")
_NOT_READ = (".js", ".ts", ".cs")


@dataclass(frozen=True)
class DroppedColumn:
    table: str
    column: str
    renamed_to: str | None
    file: str
    line: int


def _events(source: bytes, rel_path: str) -> list[dict]:
    suffix = PurePosixPath(rel_path).suffix
    if suffix == ".sql":
        return sql_events_from_text(source.decode("utf-8", "replace"), rel_path)[0]
    if suffix == ".rb":
        events = rails_events_from_source(source, rel_path)
    elif suffix == ".php":
        events = laravel_events_from_source(source, rel_path)
    elif looks_like_django_migration(source):
        events = django_events_from_source(source, rel_path)
    elif b"down_revision" in source:
        events = alembic_events_from_source(source, rel_path)
    else:
        return []
    out: list[dict] = []
    for event in events:
        if event["kind"] == "raw_sql":
            out += [{**e, "line": event["line"]} for e in sql_events_from_text(event["sql"], rel_path)[0]]
        else:
            out.append(event)
    return out


def migration_changes(repo: Path, changes: Sequence[FileChange]) -> list[FileChange]:
    """The changes that touch a migration file, in path order, which is the order migrations run in."""
    directories = [f"{d['path']}/" for d in _detect_migration_directories(repo)]
    return sorted((c for c in changes if c.status != "deleted" and PurePosixPath(c.path).suffix in (*_READ, *_NOT_READ)
                   and any(c.path.startswith(d) for d in directories)), key=lambda c: c.path)


def dropped_columns(repo: Path, changes: Sequence[FileChange], schema: dict) -> tuple[list[DroppedColumn], list[str]]:
    """The columns that migrations added by `changes` drop or rename, and what could not be read. `schema` is the schema after
    the change: a column it still has was put back and is left out, and so are columns of a table the change adds or removes."""
    found: dict[tuple[str, str], DroppedColumn] = {}
    limits: list[str] = []
    new_tables: set[str] = set()
    for change in migration_changes(repo, changes):
        if change.path.endswith(_NOT_READ):
            limits.append(f"{change.path}: dropped columns are not read from this kind of migration")
            continue
        if change.status == "modified":
            limits.append(f"{change.path}: an edited migration, so columns it drops were not checked")
            continue
        if change.status == "renamed":
            continue
        try:
            events = _events((repo / change.path).read_bytes(), change.path)
        except (OSError, RecursionError) as exc:
            limits.append(f"{change.path}: the migration could not be read ({type(exc).__name__})")
            continue
        for event in events:
            kind, table = event["kind"], event.get("table")
            if kind == "create_table":
                new_tables.add(table)
            elif kind == "remove_table":
                found = {key: drop for key, drop in found.items() if key[0] != table}
            elif kind == "rename_table":
                old, new = event["old_table"], event["new_table"]
                if old in new_tables:
                    new_tables.add(new)
                found = {((new, c) if t == old else (t, c)): (replace(drop, table=new) if t == old else drop)
                         for (t, c), drop in found.items()}
            elif kind in ("remove_column", "rename_column") and table not in new_tables:
                column = event["name"] if kind == "remove_column" else event["old_name"]
                found.setdefault((table, column), DroppedColumn(table, column, event.get("new_name"), change.path, event["line"]))
    present = {(t["name"], c["name"]) for t in schema.get("tables") or [] for c in t["columns"]}
    return [drop for key, drop in found.items() if key not in present], limits
