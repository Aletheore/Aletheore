"""Which database columns a change drops or renames, read from the migrations it adds."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from aletheore.diff_symbols import FileChange
from aletheore.orm_migrations import (
    alembic_events_from_source,
    alembic_order,
    django_events_from_source,
    laravel_events_from_source,
    looks_like_django_migration,
    rails_events_from_source,
)
from aletheore.scanner.detect import _detect_migration_directories
from aletheore.schema_map import _merge_schema_events, event_column, sql_dialect, sql_events_from_text

_READ = (".py", ".rb", ".php", ".sql")
_NOT_READ = (".js", ".ts", ".cs")
# Statements that may drop a column in a way the readers do not follow, and the ones that only sound like it.
_MAY_DROP = re.compile(r"drop|remove|rename|revert|SeparateDatabaseAndState", re.I)
_OTHER_DROPS = re.compile(r"index|foreign_?key|dropForeign\(|unique|constraint\b|primary|check|trigger|function|view", re.I)
_DROPS_COLUMNS = re.compile(rb"remove_\w*column|drop_column|RemoveField|dropColumn|DROP\s+COLUMN", re.I)
_ROLLBACK = re.compile(rb"def downgrade\b|def (?:self\.)?down\b|function down\b|\w+\.down\b")


@dataclass(frozen=True)
class DroppedColumn:
    table: str
    column: str
    renamed_to: str | None
    file: str
    line: int
    relation: str | None = None  # the Django field, when the column is its foreign key


def _sql_events(text: str, rel_path: str, repo: Path) -> list[dict]:
    events, unsupported = sql_events_from_text(text, rel_path, dialect=sql_dialect(repo, rel_path))
    return events + [{"kind": "unsupported", **u} for u in unsupported]


def _events(source: bytes, rel_path: str, repo: Path) -> list[dict]:
    suffix = PurePosixPath(rel_path).suffix
    if suffix == ".sql":
        return _sql_events(source.decode("utf-8", "replace"), rel_path, repo)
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
            out += [{**e, "line": event["line"]} for e in _sql_events(event["sql"], rel_path, repo)]
        else:
            out.append(event)
    return out


def migration_changes(repo: Path, changes: Sequence[FileChange]) -> list[FileChange]:
    """The changes that touch a migration file, in the order migrations run: by path, and Alembic's by revision."""
    directories = [f"{d['path']}/" for d in _detect_migration_directories(repo)]
    found = sorted((c for c in changes if c.status != "deleted" and PurePosixPath(c.path).suffix in (*_READ, *_NOT_READ)
                    and any(c.path.startswith(d) for d in directories)), key=lambda c: c.path)
    alembic: dict[str, bytes] = {}
    for change in found:
        if change.path.endswith(".py"):
            try:
                source = (repo / change.path).read_bytes()
            except OSError:
                continue  # dropped_columns names it
            if b"down_revision" in source:
                alembic[change.path] = source
    if len(alembic) > 1:
        by_path = {c.path: c for c in found}
        ordered = iter(alembic_order(alembic))
        found = [by_path[next(ordered)] if c.path in alembic else c for c in found]
    return found


def _fields_before(repo: Path, change: str, added: set[str]) -> dict[str, dict]:
    """The tables of a Django app before `change`, from the migrations beside it: only they say which field is a foreign key."""
    tables: dict[str, dict] = {}
    for path in sorted((repo / change).parent.glob("*.py")):
        rel = path.relative_to(repo).as_posix()
        if rel not in added:
            try:
                sibling = path.read_bytes()
            except OSError:
                continue
            _merge_schema_events(tables, [], [], [], _events(sibling, rel, repo))
    return tables


def dropped_columns(repo: Path, changes: Sequence[FileChange], schema: dict) -> tuple[list[DroppedColumn], list[str]]:
    """The columns that migrations added by `changes` drop or rename, and what could not be read. `schema` is the schema after
    the change: a column it still has was put back and is left out, and so are columns of a table the change adds or removes."""
    found: dict[tuple[str, str], DroppedColumn] = {}
    limits: list[str] = []
    new_tables: set[str] = set()
    added = {c.path for c in changes if c.status == "added"}
    apps: dict[Path, dict[str, dict]] = {}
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
            source = (repo / change.path).read_bytes()
            events = _events(source, change.path, repo)
            folder = (repo / change.path).parent
            if folder not in apps and any(e.get("names_a_field") for e in events):
                apps[folder] = _fields_before(repo, change.path, added)
        except (OSError, RecursionError) as exc:
            limits.append(f"{change.path}: the migration could not be read ({type(exc).__name__})")
            continue
        missed = {e["line"] for e in events if e["kind"] == "unsupported" and _MAY_DROP.search(e["statement"]) and not _OTHER_DROPS.search(e["statement"])}
        if not events and _DROPS_COLUMNS.search(_ROLLBACK.split(source)[0]):
            missed = {1}
        before = apps.get(folder)
        for event in events:
            kind, table = event["kind"], event.get("table")
            relation, new_name = None, event.get("new_name")
            if event.get("names_a_field") and before is not None and table in before:
                key = "name" if kind == "remove_column" else "old_name"
                field, columns = event[key], before[table]["columns"]
                column = event_column(columns, event, key)
                if column != field:
                    relation, new_name = field, new_name and f"{new_name}_id"
                elif not any(c["name"] == field for c in columns):
                    _merge_schema_events(before, [], [], [], [event])
                    missed.add(event["line"])  # a many-to-many field, or a column with a name of its own
                    continue
                event = {**event, key: column}
            if before is not None:
                _merge_schema_events(before, [], [], [], [{**event, **({"new_name": new_name} if new_name else {})}])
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
                found.setdefault((table, column), DroppedColumn(table, column, new_name, change.path, event["line"], relation))
        limits += [f"{change.path}:{line}: this may drop a column, but it could not be followed" for line in sorted(missed)]
    present = {(t["name"], c["name"]) for t in schema.get("tables") or [] for c in t["columns"]}
    return [drop for key, drop in found.items() if key not in present], limits
