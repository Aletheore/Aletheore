"""Where code uses a database column, in Django, SQLAlchemy, Rails and Laravel. Worked out on demand from the files on disk."""

from __future__ import annotations

import difflib
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from aletheore.column_use.dropped import DroppedColumn, dropped_columns, migration_changes
from aletheore.column_use.link import Use, link_columns
from aletheore.column_use.models import READ_SUFFIXES, code_files, find_models
from aletheore.diff_symbols import FileChange
from aletheore.scanner.detect import _detect_migration_directories
from aletheore.schema_map import extract_schema

__all__ = ["READ_SUFFIXES", "ColumnUseError", "column_use", "dropped_column_uses"]

POSSIBLE_SHOWN = 5
_LEFT_OUT = "column uses are not looked for in migrations, tests, seeds and vendored code"


class ColumnUseError(ValueError):
    """The target is not a column of this repository's database."""


def _schema(repo: Path) -> dict:
    return extract_schema(repo, [d["path"] for d in _detect_migration_directories(repo)])


def _with(schema: dict, drops: Sequence[DroppedColumn]) -> dict:
    """The schema with the dropped columns back on their tables."""
    tables = {t["name"]: {"name": t["name"], "columns": list(t["columns"])} for t in schema.get("tables") or []}
    for drop in drops:
        tables.setdefault(drop.table, {"name": drop.table, "columns": []})["columns"].append({"name": drop.column})
    return {"tables": list(tables.values())}


def _uses(repo: Path, schema: dict, wanted: set[tuple[str, str]], dropped: dict[tuple[str, str], str | None] | None = None) -> tuple[list[Use], list[str]]:
    files, unread = code_files(repo)
    skipped: list[str] = []
    models = find_models(files, schema, skipped)
    uses = link_columns(files, models, wanted, skipped, dropped)
    unread = sorted({*unread, *skipped})
    limits = [_LEFT_OUT]
    bare = sorted({table for table, _ in wanted} - {m.table for m in models.values()})
    if bare:
        limits.append(f"no model was found for table {', '.join(bare)}, so only lines that name the table itself could be found")
    if unread:
        shown = ", ".join(unread[:3]) + (" and others" if len(unread) > 3 else "")
        limits.append(f"{len(unread)} files could not be read for column uses: {shown}")
    return uses, limits


def _rows(uses: Sequence[Use], table: str, column: str, certainty: str) -> list[dict]:
    return [{k: v for k, v in asdict(u).items() if k not in ("table", "column")}
            for u in uses if (u.table, u.column, u.certainty) == (table, column, certainty)]


def dropped_column_uses(repo: Path, changes: Sequence[FileChange]) -> dict:
    """The columns `changes` drop or rename, each with the code that still uses it."""
    if not migration_changes(repo, changes):
        return {"columns": [], "limits": []}
    schema = _schema(repo)
    drops, limits = dropped_columns(repo, changes, schema)
    if not drops:
        return {"columns": [], "limits": limits}
    uses, more = _uses(repo, _with(schema, drops), {(d.table, d.column) for d in drops},
                       {(d.table, d.column): d.relation for d in drops})
    columns = []
    for drop in drops:
        possible = _rows(uses, drop.table, drop.column, "possible")
        columns.append({**{k: v for k, v in asdict(drop).items() if k != "relation"}, "used": _rows(uses, drop.table, drop.column, "used"),
                        "possible": possible[:POSSIBLE_SHOWN], "possible_total": len(possible)})
    return {"columns": columns, "limits": limits + more}


def _closest(name: str, names: Sequence[str]) -> str:
    near = difflib.get_close_matches(name, names, n=1)
    return near[0] if near else ""


def column_use(repo: Path, target: str) -> dict:
    """Every use of the column `target`, given as TABLE.COLUMN. Raises ColumnUseError when there is no such column."""
    table, dot, column = target.strip().rpartition(".")
    if not (dot and table and column):
        raise ColumnUseError(f"give the column as TABLE.COLUMN, such as users.email, not {target!r}")
    schema = _schema(repo)
    tables = {t["name"]: [c["name"] for c in t["columns"]] for t in schema.get("tables") or []}
    if not tables:
        raise ColumnUseError("no database tables could be read from this repository's migrations")
    if table not in tables:
        near = _closest(table, list(tables))
        raise ColumnUseError(f"no table named {table}" + (f"; did you mean {near}.{column}?" if near else ""))
    if column not in tables[table]:
        near = _closest(column, tables[table])
        raise ColumnUseError(f"{table} has no column named {column}" + (f"; did you mean {table}.{near}?" if near else ""))
    uses, limits = _uses(repo, schema, {(table, column)})
    return {"table": table, "column": column, "used": _rows(uses, table, column, "used"),
            "possible": _rows(uses, table, column, "possible"), "limits": limits}
