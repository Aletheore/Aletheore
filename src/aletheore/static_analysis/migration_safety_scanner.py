"""Flag destructive migration operations with no recognizable rollback path."""

from __future__ import annotations

import os
import re
import ast
from pathlib import Path

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, PY_LANGUAGE, _rel
from aletheore.scope_filter import is_test_path
from aletheore.static_analysis._exclusions import excluded_dir_names
from tree_sitter import Parser

_MAX_FILES = 2_000
_MAX_DIRECTORIES = 20_000
_MAX_FILE_BYTES = 1_000_000
_MAX_TOTAL_BYTES = 32 * 1024 * 1024
_MAX_FINDINGS = 500
_MAX_MODEL_FILES = 5_000
_DJANGO_FIELDS = {
    "AutoField", "BigAutoField", "SmallAutoField", "BooleanField", "CharField",
    "DateField", "DateTimeField", "DecimalField", "DurationField", "EmailField",
    "FileField", "FilePathField", "FloatField", "IntegerField", "BigIntegerField",
    "GenericIPAddressField", "JSONField", "SlugField", "TextField", "TimeField",
    "UUIDField", "ForeignKey", "OneToOneField", "PositiveIntegerField",
    "PositiveSmallIntegerField", "BinaryField", "URLField", "ImageField",
}
_DJANGO_MANY_TO_MANY = {"ManyToManyField"}
_MIGRATION_PATH = re.compile(r"(?:^|/)(?:migrations?|alembic|versions)(?:/|$)", re.I)
_DESTRUCTIVE = re.compile(
    r"\b(?:DROP\s+(?:TABLE|COLUMN|INDEX|CONSTRAINT)|TRUNCATE\s+(?:TABLE\s+)?|"
    r"dropTable|dropColumn|dropIndex|removeColumn|remove_column|remove_reference|"
    r"drop_table|drop_column|drop_index|dropIfExists|DeleteModel|RemoveField|"
    r"RemoveColumn|DropTable|DropColumn|DropIndex|DropForeignKey|DropPrimaryKey)\b",
    re.IGNORECASE,
)
_ROLLBACK = re.compile(
    r"(?:\bdown\s*\(|\bdowngrade\s*\(|\brollback\s*\(|\brevert\s*\(|"
    r"\bdef\s+(?:down|downgrade)\b|\bmigrate:down\b|--\s*down\b|"
    r"\breversible\b|exports\.down\b|module\.exports\s*=\s*\{[^}]*\bdown\b)",
    re.IGNORECASE | re.DOTALL,
)


def _migration_files(root: Path) -> tuple[list[Path], list[str]]:
    files: list[Path] = []
    skipped: list[str] = []
    excluded = set(excluded_dir_names(root))
    total_bytes = 0
    directories = 0
    for current, dirs, names in os.walk(root, followlinks=False):
        directories += 1
        if directories > _MAX_DIRECTORIES:
            skipped.append(f"migration-safety scan reached its {_MAX_DIRECTORIES}-directory cap")
            break
        here = Path(current)
        dirs[:] = sorted(
            name for name in dirs
            if name not in excluded and not (here / name).is_symlink()
        )
        for name in sorted(names):
            path = here / name
            if path.is_symlink():
                continue
            relative = _rel(root, path)
            if relative is None or not _MIGRATION_PATH.search(relative):
                continue
            if path.suffix.lower() != ".sql" and path.suffix.lower() not in LANGUAGE_BY_EXTENSION:
                continue
            if is_test_path(relative):
                continue
            try:
                size = path.stat().st_size
            except OSError:
                skipped.append(f"{relative}: could not stat migration")
                continue
            if size > _MAX_FILE_BYTES:
                skipped.append(f"{relative}: exceeds migration size limit")
                continue
            if len(files) >= _MAX_FILES or total_bytes + size > _MAX_TOTAL_BYTES:
                skipped.append("migration-safety scan reached its file or byte inventory cap")
                return files, skipped[:100]
            files.append(path)
            total_bytes += size
    return files, skipped[:100]


def _literal_string(node, source: bytes) -> str | None:
    if node is None:
        return None
    try:
        value = ast.literal_eval(source[node.start_byte:node.end_byte].decode("utf-8"))
    except (SyntaxError, ValueError, UnicodeDecodeError):
        return None
    return value if isinstance(value, str) else None


def _django_model_fields(source: bytes, model_node) -> list[tuple[str, int, bool]] | None:
    """Return comparable direct fields, or None when model layout is ambiguous."""
    superclasses = model_node.child_by_field_name("superclasses")
    body = model_node.child_by_field_name("body")
    if superclasses is None or body is None:
        return None
    bases = source[superclasses.start_byte:superclasses.end_byte].decode("utf-8", "replace")
    body_text = source[body.start_byte:body.end_byte].decode("utf-8", "replace")
    if "," in bases or re.search(r"\b(?:abstract\s*=\s*True|managed\s*=\s*False|db_table\s*=)", body_text):
        return None
    result: list[tuple[str, int, bool]] = []
    for statement in body.named_children:
        if statement.type != "expression_statement" or not statement.named_children:
            continue
        assignment = statement.named_children[0]
        if assignment.type != "assignment":
            continue
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        if left is None or left.type != "identifier" or right is None or right.type != "call":
            continue
        function = right.child_by_field_name("function")
        if function is None:
            continue
        method = source[function.start_byte:function.end_byte].decode("utf-8", "replace").rsplit(".", 1)[-1]
        if method in _DJANGO_MANY_TO_MANY or method not in _DJANGO_FIELDS:
            continue
        name = source[left.start_byte:left.end_byte].decode("utf-8", "replace")
        column = f"{name}_id" if method in {"ForeignKey", "OneToOneField"} else name
        arguments = right.child_by_field_name("arguments")
        if arguments is not None:
            for argument in arguments.named_children:
                if argument.type != "keyword_argument":
                    continue
                key = argument.child_by_field_name("name")
                value = argument.child_by_field_name("value")
                if key is not None and source[key.start_byte:key.end_byte] == b"db_column":
                    explicit = _literal_string(value, source)
                    column = explicit if explicit is not None else ""
        result.append((column, statement.start_point.row + 1, bool(column)))
    return result


def _django_model_migration_hints(root: Path, migrations: list[Path]) -> tuple[list[dict], list[str]]:
    """Compare direct Django model fields with the replayed migration schema.

    This is intentionally limited to plain models.Model subclasses and the
    field classes listed above. Inherited/abstract models, explicit table
    names, unmanaged models and custom fields are not guessed.
    """
    migration_dirs = sorted({path.parent.relative_to(root).as_posix() for path in migrations})
    if not migration_dirs:
        return [], []
    app_dirs: dict[str, list[str]] = {}
    for directory in migration_dirs:
        if Path(directory).name.lower() in {"migration", "migrations", "versions", "alembic"}:
            app_dirs.setdefault(Path(directory).parent.name.lower(), []).append(directory)
    if not app_dirs:
        return [], []

    model_files: list[Path] = []
    total_bytes = 0
    skipped: list[str] = []
    excluded = set(excluded_dir_names(root))
    directories = 0
    for current, dirs, names in os.walk(root, followlinks=False):
        directories += 1
        here = Path(current)
        dirs[:] = sorted(name for name in dirs if name not in excluded and not (here / name).is_symlink())
        for name in sorted(names):
            path = here / name
            if path.is_symlink() or path.suffix.lower() != ".py":
                continue
            parts = path.relative_to(root).parts
            if "models" not in {part.lower() for part in parts[:-1]} and name != "models.py":
                continue
            if len(model_files) >= _MAX_MODEL_FILES:
                skipped.append(f"Django model scan reached its {_MAX_MODEL_FILES}-file cap")
                break
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size > _MAX_FILE_BYTES or total_bytes + size > _MAX_TOTAL_BYTES:
                skipped.append(f"{_rel(root, path) or name}: exceeds Django model inventory size limit")
                continue
            model_files.append(path)
            total_bytes += size
        if directories >= _MAX_DIRECTORIES:
            skipped.append(f"Django model scan reached its {_MAX_DIRECTORIES}-directory cap")
            break

    if not model_files:
        return [], skipped[:100]
    try:
        from aletheore.schema_map import extract_schema

        schema = extract_schema(root, migration_dirs)
    except Exception as exc:  # schema extraction is advisory; preserve other checks
        return [], [*skipped, f"Django model drift comparison skipped: schema extraction failed ({type(exc).__name__})"][:100]
    schema_by_table = {
        str(table.get("name", "")).lower(): {str(column.get("name", "")).lower() for column in table.get("columns", [])}
        for table in schema.get("tables", [])
    }
    findings: list[dict] = []
    for path in model_files:
        relative = _rel(root, path)
        if relative is None:
            continue
        parts = Path(relative).parts
        if "models" in {part.lower() for part in parts[:-1]}:
            model_index = next(i for i, part in enumerate(parts[:-1]) if part.lower() == "models")
            app_label = parts[model_index - 1].lower() if model_index else ""
        else:
            app_label = path.parent.name.lower()
        if app_label not in app_dirs:
            continue
        source_text = read_text_or_none(path, encoding="utf-8", errors="strict", max_bytes=_MAX_FILE_BYTES)
        if source_text is None or "models.Model" not in source_text and "Model):" not in source_text:
            continue
        source = source_text.encode("utf-8")
        tree = Parser(PY_LANGUAGE).parse(source)
        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            if node.type != "class_definition":
                stack.extend(reversed(node.named_children))
                continue
            bases_node = node.child_by_field_name("superclasses")
            name_node = node.child_by_field_name("name")
            body = node.child_by_field_name("body")
            if bases_node is None or name_node is None or body is None:
                continue
            bases = source[bases_node.start_byte:bases_node.end_byte].decode("utf-8", "replace")
            if not re.search(r"(?:^|[.(])Model(?:\)|,|\s|$)", bases):
                continue
            class_name = source[name_node.start_byte:name_node.end_byte].decode("utf-8", "replace")
            table_name = f"{app_label}_{class_name.lower()}".lower()
            model_columns = _django_model_fields(source, node)
            if model_columns is None:
                skipped.append(f"{relative}:{name_node.start_point.row + 1}: inherited or custom Django model layout is not compared")
                continue
            table_columns = schema_by_table.get(table_name)
            if table_columns is None:
                findings.append({
                    "tool": "migration_safety",
                    "rule_id": "django-model-table-missing-from-migrations",
                    "severity": "minor",
                    "type": "bug",
                    "path": relative,
                    "line": name_node.start_point.row + 1,
                    "message": f"Django model {class_name} has no matching table {table_name!r} in the replayed local migrations.",
                    "hint": True,
                })
                continue
            for column, line, known in model_columns:
                if not known:
                    skipped.append(f"{relative}:{line}: dynamic db_column cannot be compared")
                elif column.lower() not in table_columns:
                    findings.append({
                        "tool": "migration_safety",
                        "rule_id": "django-model-field-missing-from-migrations",
                        "severity": "minor",
                        "type": "bug",
                        "path": relative,
                        "line": line,
                        "message": f"Django model field {column!r} is absent from the replayed migration table {table_name!r}.",
                        "hint": True,
                    })
    return findings[:_MAX_FINDINGS], skipped[:100]


def _alembic_parallel_table_hints(root: Path, migrations: list[Path]) -> tuple[list[dict], list[str]]:
    """Flag incomparable Alembic revisions that both touch one table.

    This detects explicit revision DAG branches in one checked-out tree. It
    does not claim that branches were created concurrently in Git; it reports
    the schema conflict risk that needs a merge review.
    """
    version_dirs = sorted({path.parent.relative_to(root).as_posix() for path in migrations
                           if path.parent.name.lower() == "versions" and path.suffix.lower() == ".py"})
    if not version_dirs:
        return [], []
    try:
        from aletheore.orm_migrations import extract_alembic_migrations

        events, sources = extract_alembic_migrations(root, version_dirs)
    except Exception as exc:
        return [], [f"Alembic branch comparison skipped: migration extraction failed ({type(exc).__name__})"]

    events_by_file: dict[str, set[str]] = {}
    for event in events:
        table = event.get("table")
        if isinstance(table, str) and table and event.get("kind") != "unsupported":
            events_by_file.setdefault(str(event.get("file", "")), set()).add(table.lower())
        elif event.get("kind") == "rename_table":
            for key in ("old_table", "new_table"):
                if isinstance(event.get(key), str):
                    events_by_file.setdefault(str(event.get("file", "")), set()).add(event[key].lower())

    records: dict[tuple[str, str], dict] = {}
    skipped: list[str] = []
    for relative in sources:
        path = root / relative
        source_text = read_text_or_none(path, encoding="utf-8", errors="strict", max_bytes=_MAX_FILE_BYTES)
        if source_text is None:
            skipped.append(f"{relative}: could not read Alembic revision metadata")
            continue
        try:
            module = ast.parse(source_text, filename=relative)
        except (SyntaxError, ValueError):
            skipped.append(f"{relative}: Alembic revision metadata could not be parsed")
            continue
        values: dict[str, object] = {}
        for statement in module.body:
            if isinstance(statement, ast.Assign):
                names = [target.id for target in statement.targets if isinstance(target, ast.Name)]
            elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                names = [statement.target.id]
            else:
                continue
            if not set(names) & {"revision", "down_revision"}:
                continue
            try:
                value = ast.literal_eval(statement.value)
            except (ValueError, TypeError, SyntaxError):
                continue
            for name in names:
                if name in {"revision", "down_revision"}:
                    values[name] = value
        revision = values.get("revision")
        down_revision = values.get("down_revision")
        if not isinstance(revision, str) or not revision:
            skipped.append(f"{relative}: dynamic Alembic revision id prevents branch comparison")
            continue
        if down_revision is None:
            parents: tuple[str, ...] = ()
        elif isinstance(down_revision, str):
            parents = (down_revision,)
        elif isinstance(down_revision, (tuple, list)) and all(isinstance(item, str) for item in down_revision):
            # Alembic merge revisions have multiple parents; they connect the
            # branches, so these edges must be preserved in the DAG.
            parents = tuple(down_revision)
        else:
            skipped.append(f"{relative}: dynamic Alembic down_revision prevents branch comparison")
            continue
        key = (str(Path(relative).parent), revision)
        records[key] = {"path": relative, "parents": parents,
                        "tables": events_by_file.get(relative, set())}

    def ancestors(key: tuple[str, str]) -> set[tuple[str, str]]:
        found: set[tuple[str, str]] = set()
        stack = list(records[key]["parents"])
        directory = key[0]
        while stack:
            revision = stack.pop()
            parent = (directory, revision)
            if parent in found or parent not in records:
                continue
            found.add(parent)
            stack.extend(records[parent]["parents"])
        return found

    ancestry = {key: ancestors(key) for key in records}
    ordered = sorted(records)
    findings: list[dict] = []
    for index, left in enumerate(ordered):
        for right in ordered[index + 1:]:
            if left in ancestry[right] or right in ancestry[left]:
                continue
            shared = records[left]["tables"] & records[right]["tables"]
            for table in sorted(shared):
                findings.append({
                    "tool": "migration_safety",
                    "rule_id": "parallel-migrations-touch-same-table",
                    "severity": "minor",
                    "type": "bug",
                    "path": records[right]["path"],
                    "line": 1,
                    "message": (
                        f"Alembic revisions {left[1]!r} ({records[left]['path']}) and "
                        f"{right[1]!r} ({records[right]['path']}) are not on the same "
                        f"revision chain and both touch table {table!r}. Review for a "
                        "parallel-branch migration conflict."
                    ),
                    "hint": True,
                })
                if len(findings) >= _MAX_FINDINGS:
                    skipped.append(f"parallel migration findings reached their {_MAX_FINDINGS}-finding cap")
                    return findings, skipped[:100]
    return findings, skipped[:100]


def _django_parallel_table_hints(root: Path, migrations: list[Path]) -> tuple[list[dict], list[str]]:
    """Flag Django migration branches with overlapping table operations."""
    migration_dirs = sorted({path.parent.relative_to(root).as_posix() for path in migrations
                             if path.parent.name.lower() in {"migration", "migrations"}
                             and path.suffix.lower() == ".py"})
    if not migration_dirs:
        return [], []
    try:
        from aletheore.orm_migrations import extract_django_migrations

        events, sources = extract_django_migrations(root, migration_dirs)
    except Exception as exc:
        return [], [f"Django branch comparison skipped: migration extraction failed ({type(exc).__name__})"]

    events_by_file: dict[str, set[str]] = {}
    for event in events:
        table = event.get("table")
        if isinstance(table, str) and table and event.get("kind") != "unsupported":
            events_by_file.setdefault(str(event.get("file", "")), set()).add(table.lower())
        elif event.get("kind") == "rename_table":
            for key in ("old_table", "new_table"):
                if isinstance(event.get(key), str):
                    events_by_file.setdefault(str(event.get("file", "")), set()).add(event[key].lower())

    records: dict[tuple[str, str], dict] = {}
    skipped: list[str] = []
    for relative in sources:
        path = root / relative
        source_text = read_text_or_none(path, encoding="utf-8", errors="strict", max_bytes=_MAX_FILE_BYTES)
        if source_text is None:
            skipped.append(f"{relative}: could not read Django migration dependencies")
            continue
        try:
            module = ast.parse(source_text, filename=relative)
        except (SyntaxError, ValueError):
            skipped.append(f"{relative}: Django migration dependencies could not be parsed")
            continue
        dependencies: object = []
        found_dependencies = False
        for statement in ast.walk(module):
            if isinstance(statement, ast.Assign):
                names = [target.id for target in statement.targets if isinstance(target, ast.Name)]
                value_node = statement.value
            elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                names = [statement.target.id]
                value_node = statement.value
            else:
                continue
            if "dependencies" not in names:
                continue
            found_dependencies = True
            try:
                dependencies = ast.literal_eval(value_node)
            except (ValueError, TypeError, SyntaxError):
                dependencies = None
            break
        if not found_dependencies or not isinstance(dependencies, (tuple, list)):
            skipped.append(f"{relative}: dynamic Django dependencies prevent branch comparison")
            continue
        app_label = path.parent.parent.name.lower()
        parents: list[tuple[str, str]] = []
        unresolved = False
        for dependency in dependencies:
            if (not isinstance(dependency, (tuple, list)) or len(dependency) != 2
                    or not all(isinstance(part, str) for part in dependency)):
                unresolved = True
                break
            dep_app, dep_name = dependency
            if dep_app.startswith("__"):
                unresolved = True
                break
            parents.append((dep_app.lower(), dep_name))
        if unresolved:
            skipped.append(f"{relative}: dynamic or swappable Django dependencies prevent branch comparison")
            continue
        key = (app_label, path.stem)
        records[key] = {"path": relative, "parents": tuple(parents),
                        "tables": events_by_file.get(relative, set())}

    def ancestors(key: tuple[str, str]) -> tuple[set[tuple[str, str]], bool]:
        found: set[tuple[str, str]] = set()
        stack = list(records[key]["parents"])
        complete = True
        while stack:
            parent = stack.pop()
            if parent in found:
                continue
            if parent not in records:
                complete = False
                continue
            found.add(parent)
            stack.extend(records[parent]["parents"])
        return found, complete

    ancestry = {key: ancestors(key) for key in records}
    ordered = sorted(records)
    findings: list[dict] = []
    for index, left in enumerate(ordered):
        for right in ordered[index + 1:]:
            left_ancestors, left_complete = ancestry[left]
            right_ancestors, right_complete = ancestry[right]
            if not left_complete or not right_complete:
                continue
            if left in right_ancestors or right in left_ancestors:
                continue
            for table in sorted(records[left]["tables"] & records[right]["tables"]):
                findings.append({
                    "tool": "migration_safety",
                    "rule_id": "parallel-migrations-touch-same-table",
                    "severity": "minor",
                    "type": "bug",
                    "path": records[right]["path"],
                    "line": 1,
                    "message": (
                        f"Django migrations {left[1]!r} ({records[left]['path']}) and "
                        f"{right[1]!r} ({records[right]['path']}) are not on the same "
                        f"migration chain and both touch table {table!r}. Review for a "
                        "parallel-branch migration conflict."
                    ),
                    "hint": True,
                })
                if len(findings) >= _MAX_FINDINGS:
                    skipped.append(f"parallel migration findings reached their {_MAX_FINDINGS}-finding cap")
                    return findings, skipped[:100]
    return findings, skipped[:100]


def check_migration_safety(repo_path: Path) -> dict:
    """Report literal destructive migration operations without rollback syntax.

    Framework-defined reverse semantics and data restoration are not proven;
    all findings are advisory hints for a migration review.
    """
    root = Path(repo_path).resolve()
    files, skipped = _migration_files(root)
    findings: list[dict] = []
    for path in files:
        relative = _rel(root, path)
        if relative is None:
            continue
        text = read_text_or_none(path, encoding="utf-8", errors="strict", max_bytes=_MAX_FILE_BYTES)
        if text is None:
            skipped.append(f"{relative}: could not read UTF-8 migration")
            continue
        # Django's operation objects define their own reverse operation;
        # Alembic requires a separately named downgrade function.
        if "migrations.Migration" in text and "operations" in text:
            continue
        if re.search(r"\bdef\s+change\b", text) and path.suffix.lower() == ".rb":
            # Rails `change` uses ActiveRecord's reversible DSL. The DSL can
            # still raise at runtime for an unrecognized operation, so this
            # scanner does not claim that every such migration is reversible.
            continue
        if _ROLLBACK.search(text):
            continue
        match = _DESTRUCTIVE.search(text)
        if not match:
            continue
        findings.append({
            "tool": "migration_safety",
            "rule_id": "destructive-migration-without-down-step",
            "severity": "minor",
            "type": "bug",
            "path": relative,
            "line": text.count("\n", 0, match.start()) + 1,
            "message": (
                f"Migration operation {match.group(0)!r} is destructive and no recognizable rollback or "
                "framework reverse operation was found in this file."
            ),
            "hint": True,
        })
        if len(findings) >= _MAX_FINDINGS:
            skipped.append(f"migration-safety findings reached their {_MAX_FINDINGS}-finding cap")
            break
    model_findings, model_skipped = _django_model_migration_hints(root, files)
    findings.extend(model_findings)
    skipped.extend(model_skipped)
    branch_findings, branch_skipped = _alembic_parallel_table_hints(root, files)
    findings.extend(branch_findings)
    skipped.extend(branch_skipped)
    django_branch_findings, django_branch_skipped = _django_parallel_table_hints(root, files)
    findings.extend(django_branch_findings)
    skipped.extend(django_branch_skipped)
    return {"checked": True, "findings": findings[:_MAX_FINDINGS], "tools_skipped": skipped[:100]}
