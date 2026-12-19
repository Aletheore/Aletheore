"""Correlate explicit SQL predicates with indexes declared in SQL migrations.

This intentionally reports only columns it can resolve from local CREATE
TABLE/INDEX statements and simple SQL WHERE/ORDER BY expressions. It handles
schema-qualified tables, explicit aliases in joined queries, and explicit
SQLAlchemy/Django model mappings. It is a hinting check, not a substitute for
a database query planner or inference through dynamic ORM model mappings.
"""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path

from aletheore.static_analysis._exclusions import excluded_dir_names
from aletheore.safe_io import read_text_or_none

_MAX_FILE_BYTES = 2 * 1024 * 1024
_MAX_FILES = 20_000
_MAX_ORM_FILES = 2_000
_MAX_ORM_TOTAL_BYTES = 32 * 1024 * 1024
_SQL_SUFFIXES = {".sql", ".psql", ".pgsql", ".plsql", ".ddl", ".dml"}
_QUERY_SUFFIXES = _SQL_SUFFIXES | {".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".kt", ".rb", ".php", ".cs", ".swift", ".c", ".h", ".cc", ".cpp", ".hpp"}
_IDENT = r'(?:"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]+\]|[A-Za-z_]\w*)'
_QUALIFIED_IDENT = rf"{_IDENT}(?:\s*\.\s*{_IDENT})*"
_CREATE_TABLE_START = re.compile(rf"\bCREATE\s+(?:(?:TEMP|TEMPORARY|UNLOGGED)\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?({_QUALIFIED_IDENT})\s*\(", re.I)
_CREATE_INDEX = re.compile(
    rf"\bCREATE\s+(?:(?:UNIQUE|FULLTEXT|SPATIAL)\s+)?(?:(?:CLUSTERED|NONCLUSTERED)\s+)?"
    rf"INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?{_QUALIFIED_IDENT}\s+ON\s+({_QUALIFIED_IDENT})"
    rf"(?:\s+USING\s+{_IDENT})?\s*\(",
    re.I | re.S,
)
_ALTER_TABLE = re.compile(rf"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?({_QUALIFIED_IDENT})\s+([\s\S]*?)(?=;|$)", re.I)
_QUERY = re.compile(rf"\bSELECT\b[\s\S]{{0,1200}}?\bFROM\s+({_QUALIFIED_IDENT})(?:\s+(?:AS\s+)?((?!(?:WHERE|ORDER|GROUP|LIMIT|JOIN|LEFT|RIGHT|INNER|OUTER|CROSS)\b){_IDENT}))?([\s\S]{{0,1000}}?)(?:;|$)", re.I)
_JOIN_REFERENCE = re.compile(rf"\bJOIN\s+({_QUALIFIED_IDENT})(?:\s+(?:AS\s+)?((?!(?:ON|USING|WHERE|ORDER|GROUP|LIMIT|JOIN|LEFT|RIGHT|INNER|OUTER|CROSS)\b){_IDENT}))?", re.I)
_STRING_LITERAL = re.compile(r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|`[^`]*`|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\\n])*\'')
_PREDICATE = re.compile(r"\bWHERE\b([\s\S]*?)(?=\b(?:GROUP\s+BY|ORDER\s+BY|LIMIT|OFFSET|RETURNING|UNION|JOIN|LEFT\s+JOIN|RIGHT\s+JOIN)\b|;|$)", re.I)
_GROUP_BY = re.compile(
    r"\bGROUP\s+BY\s+([\s\S]*?)(?=\b(?:HAVING|ORDER\s+BY|LIMIT|OFFSET|RETURNING|UNION)\b|;|$)",
    re.I,
)
_ORDER_BY = re.compile(r"\bORDER\s+BY\s+([^;\n]*)", re.I)
_COLUMN = re.compile(
    rf"(?<!\w)(?:(?P<qual>{_QUALIFIED_IDENT})\s*\.\s*)?(?P<col>{_IDENT})\s*"
    r"(?P<op>=|<>|!=|>=|<=|>|<|\bILIKE\b|\bLIKE\b|\bSIMILAR\s+TO\b|"
    r"\bBETWEEN\b|\bIN\s*\(|\bIS\b)",
    re.I,
)
_FUNCTION_INDEX_EXPRESSION = re.compile(
    rf"(?P<function>{_QUALIFIED_IDENT})\s*\(\s*"
    rf"(?:(?P<qual>{_IDENT})\s*\.\s*)?(?P<column>{_IDENT})\s*\)",
    re.I,
)
_FUNCTION_PREDICATE = re.compile(
    rf"(?P<function>{_QUALIFIED_IDENT})\s*\(\s*"
    rf"(?:(?P<qual>{_IDENT})\s*\.\s*)?(?P<column>{_IDENT})\s*\)\s*"
    r"(?P<op>=|<>|!=|>=|<=|>|<|\bILIKE\b|\bLIKE\b|\bSIMILAR\s+TO\b|"
    r"\bBETWEEN\b|\bIN\s*\(|\bIS\b)",
    re.I,
)
_GROUP_COLUMN = re.compile(rf"\s*(?:(?P<qual>{_IDENT})\s*\.\s*)?(?P<col>{_IDENT})\s*\Z", re.I)
_DJANGO_QUERY = re.compile(
    r"\b(?P<model>[A-Z]\w*)\s*\.\s*objects"
    r"(?P<chain>(?:\s*\.\s*(?:filter|exclude|order_by)\s*\([^)]{0,2048}\)){1,8})",
    re.I,
)
_SQLALCHEMY_METHOD = re.compile(r"\.\s*(?P<method>filter|filter_by|where|exclude|order_by)\s*\((?P<args>[^)]{0,2048})\)", re.I)
_SQLALCHEMY_QUERY = re.compile(
    r"\b(?:query|select)\s*\(\s*(?P<model>[A-Z]\w*)\s*\)"
    r"(?P<chain>(?:\s*\.\s*(?:filter|filter_by|where|order_by|join|outerjoin|options|distinct)\s*\([^)]{0,2048}\)){1,12})",
    re.I,
)
_DJANGO_LOOKUP_PART = r"[A-Za-z_](?:[A-Za-z0-9]|_(?!_))*"
_DJANGO_FIELDS = re.compile(rf"\b({_DJANGO_LOOKUP_PART})(?:__{_DJANGO_LOOKUP_PART})*\s*=")
_ORDER_FIELDS = re.compile(r"['\"]-?([A-Za-z_]\w*)['\"]|\b[A-Z]\w*\.([A-Za-z_]\w*)\b")
_SQLALCHEMY_FIELDS = re.compile(r"\b[A-Z]\w*\.([A-Za-z_]\w*)\s*(?:==|!=|>=|<=|>|<|\.asc\s*\(|\.desc\s*\()")
_SQLALCHEMY_EQUALITIES = re.compile(r"\b[A-Z]\w*\.([A-Za-z_]\w*)\s*==")


def _identifier(value: str) -> str:
    # Schema-qualified DDL and SQL references compare against the local table
    # name. Preserve quoted component boundaries while normalizing the leaf.
    value = re.split(r"\s*\.\s*", value.strip())[-1].strip()
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1].replace('""', '"')
    elif value.startswith("`") and value.endswith("`"):
        value = value[1:-1].replace("``", "`")
    elif value.startswith("[") and value.endswith("]"):
        value = value[1:-1].replace("]]", "]")
    return value.lower()


def _function_index_key(function: str, column: str) -> str:
    return f"@expr:{_identifier(function)}({_identifier(column)})"


def _index_key(value: str) -> str:
    """Normalize a simple column or one-argument function index key."""
    value = re.sub(r"\s+(?:ASC|DESC)(?:\s+NULLS\s+(?:FIRST|LAST))?\s*$", "", value.strip(), flags=re.I)
    if re.fullmatch(_IDENT, value):
        return _identifier(value)
    expression = _FUNCTION_INDEX_EXPRESSION.fullmatch(value)
    if expression:
        return _function_index_key(expression.group("function"), expression.group("column"))
    # Preserve complex syntax as an opaque key. It cannot accidentally match
    # a simple column or a different expression in the bounded query parser.
    return "@expr:" + re.sub(r"\s+", "", value).lower()


def _mask_sql_comments(text: str) -> str:
    """Replace SQL comments with spaces without changing offsets or line breaks."""
    chars = list(text)
    index = 0
    quote: str | None = None
    while index < len(text):
        char = text[index]
        if quote is not None:
            if char == quote:
                if index + 1 < len(text) and text[index + 1] == quote:
                    index += 2
                    continue
                quote = None
            elif char == "\\" and quote in {"'", '"', "`"}:
                index += 2
                continue
            elif quote == "[" and char == "]":
                if index + 1 < len(text) and text[index + 1] == "]":
                    index += 2
                    continue
                quote = None
            index += 1
            continue
        if char in {"'", '"', "`", "["}:
            quote = "]" if char == "[" else char
            index += 1
            continue
        mysql_hash_comment = char == "#" and (
            index + 1 < len(text) and text[index + 1].isspace()
        )
        line_comment = text.startswith("--", index) or mysql_hash_comment
        block_comment = text.startswith("/*", index)
        if line_comment:
            end = text.find("\n", index)
            end = len(text) if end < 0 else end
            for position in range(index, end):
                chars[position] = " "
            index = end
            continue
        if block_comment:
            end = text.find("*/", index + 2)
            end = len(text) if end < 0 else end + 2
            for position in range(index, end):
                if chars[position] != "\n":
                    chars[position] = " "
            index = end
            continue
        index += 1
    return "".join(chars)


def _table_definitions(text: str):
    """Yield table name/body pairs while respecting nested SQL expressions."""
    for match in _CREATE_TABLE_START.finditer(text):
        start = match.end()
        depth = 1
        quote: str | None = None
        index = start
        while index < len(text) and depth:
            char = text[index]
            if quote:
                if char == quote:
                    if index + 1 < len(text) and text[index + 1] == quote:
                        index += 2
                        continue
                    quote = None
            elif char in {"'", '"', "`"}:
                quote = char
            elif char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            index += 1
        if depth == 0:
            yield _identifier(match.group(1)), text[start:index - 1]


def _split_table_elements(body: str) -> list[str]:
    """Split CREATE TABLE elements without splitting type/expression arguments."""
    elements: list[str] = []
    start = depth = 0
    quote: str | None = None
    index = 0
    while index < len(body):
        char = body[index]
        if quote:
            if char == quote:
                if index + 1 < len(body) and body[index + 1] == quote:
                    index += 2
                    continue
                quote = None
        elif char in {"'", '"', "`", "["}:
            quote = "]" if char == "[" else char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            elements.append(body[start:index])
            start = index + 1
        index += 1
    elements.append(body[start:])
    return elements


def _matching_parenthesis(text: str, opening: int) -> int | None:
    """Find a closing parenthesis while ignoring quoted strings and identifiers."""
    depth = 0
    quote: str | None = None
    index = opening
    while index < len(text):
        char = text[index]
        if quote:
            if char == quote:
                if index + 1 < len(text) and text[index + 1] == quote:
                    index += 2
                    continue
                quote = None
        elif char in {"'", '"', "`", "["}:
            quote = "]" if char == "[" else char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


_IndexDefinition = tuple[tuple[str, ...], str | None]


def _index_catalog(repo: Path, sql_files: list[Path]) -> dict[str, list[_IndexDefinition]]:
    catalog: dict[str, list[_IndexDefinition]] = {}
    schemas: list[tuple[Path, str]] = []
    for path in sql_files:
        text = read_text_or_none(path, max_bytes=_MAX_FILE_BYTES)
        if text is None:
            continue
        text = _mask_sql_comments(text)
        schemas.append((path, text))
        for table, body in _table_definitions(text):
            indexes = catalog.setdefault(table, [])
            for key in re.finditer(r"\bPRIMARY\s+KEY\s*\(([^)]*)\)", body, re.I):
                columns = tuple(_identifier(part.split()[0]) for part in key.group(1).split(",") if part.strip())
                if columns:
                    indexes.append((columns, None))
            for element in _split_table_elements(body):
                if re.match(r"\s*(?:CONSTRAINT|PRIMARY|UNIQUE|FOREIGN|CHECK)\b", element, re.I):
                    continue
                column = re.match(rf"\s*({_IDENT})\s+([\s\S]*)", element)
                if column and re.search(r"\b(?:PRIMARY\s+KEY|UNIQUE)\b", column.group(2), re.I):
                    indexes.append(((_identifier(column.group(1)),), None))
            for constraint in re.finditer(r"\bUNIQUE\s*\(([^)]*)\)", body, re.I):
                columns = tuple(
                    _identifier(part.split()[0])
                    for part in constraint.group(1).split(",")
                    if part.strip()
                )
                if columns:
                    indexes.append((columns, None))
            # MySQL and MariaDB commonly declare secondary indexes inline
            # inside CREATE TABLE rather than with a separate CREATE INDEX.
            for key in re.finditer(
                rf"\b(?:UNIQUE\s+)?(?:KEY|INDEX)\s+(?:{_IDENT}\s*)?\(([^)]*)\)", body, re.I,
            ):
                columns = tuple(
                    _identifier(re.match(_IDENT, part.strip()).group(0))
                    for part in key.group(1).split(",")
                    if part.strip() and re.match(_IDENT, part.strip())
                )
                if columns:
                    indexes.append((columns, None))
    for _path, text in schemas:
        for match in _CREATE_INDEX.finditer(text):
            table = _identifier(match.group(1))
            if table not in catalog:
                continue
            closing = _matching_parenthesis(text, match.end() - 1)
            if closing is None:
                continue
            columns = tuple(
                _index_key(part)
                for part in _split_table_elements(text[match.end():closing])
                if part.strip()
            )
            if columns:
                suffix = text[closing + 1:]
                predicate_match = re.match(
                    r"\s*(?:INCLUDE\s*\([^)]*\)\s*)?WHERE\s+([\s\S]*?)(?=;|$)",
                    suffix,
                    re.I,
                )
                predicate = predicate_match.group(1).strip() if predicate_match else None
                catalog[table].append((columns, predicate))
        for match in _ALTER_TABLE.finditer(text):
            table = _identifier(match.group(1))
            if table not in catalog:
                continue
            for element in _split_table_elements(match.group(2)):
                # ALTER TABLE ADD INDEX/KEY is common in MySQL and MariaDB;
                # PostgreSQL and SQL Server migrations commonly add primary
                # or unique constraints this way. Do not treat foreign keys
                # as indexes: SQL Server and PostgreSQL do not create those
                # automatically.
                primary_or_unique = re.search(
                    r"\b(?:PRIMARY\s+KEY|UNIQUE(?:\s+(?:KEY|INDEX))?)"
                    r"(?:\s+(?:CLUSTERED|NONCLUSTERED))?\s*\(([^)]*)\)",
                    element,
                    re.I,
                )
                if primary_or_unique:
                    columns = tuple(
                        _identifier(part.split()[0])
                        for part in primary_or_unique.group(1).split(",")
                        if part.strip()
                    )
                    if columns:
                        catalog[table].append((columns, None))
                    continue
                added_index = re.search(
                    rf"\b(?:KEY|INDEX)\s+(?:{_IDENT}\s*)?\(([^)]*)\)",
                    element,
                    re.I,
                )
                if added_index:
                    columns = tuple(
                        _identifier(part.split()[0])
                        for part in added_index.group(1).split(",")
                        if part.strip()
                    )
                    if columns:
                        catalog[table].append((columns, None))
    return catalog


def _partial_index_applies(
    predicate: str | None,
    query_conditions: list[str],
    aliases: dict[str, str],
    table: str,
    query_alias: str | None,
) -> bool:
    """Treat partial indexes as usable only when a simple query predicate implies them."""
    if predicate is None:
        return True
    index_condition = re.sub(r"\s+", "", predicate).lower()
    if not index_condition:
        return False
    for query_condition in query_conditions:
        # A matching term on one side of OR does not imply the partial-index
        # predicate for every row. Keep this conservative instead of claiming
        # that the partial index covers a query the planner may not use it for.
        if re.search(r"\bOR\b", query_condition, re.I):
            continue
        normalized = re.sub(r"\s+", "", query_condition).lower()
        alias = query_alias if query_alias and aliases.get(query_alias) == table else table
        normalized = normalized.replace(f"{alias.lower()}.", "")
        if re.search(
            rf"(?<![a-z0-9_.]){re.escape(index_condition)}(?![a-z0-9_.])",
            normalized,
        ):
            return True
    return False


def _index_covers_column(
    definition: _IndexDefinition,
    column: str,
    expression_key: str | None,
    equalities: set[str],
    query_conditions: list[str],
    aliases: dict[str, str],
    table: str,
    query_alias: str | None,
    group_by_columns: list[str] | None = None,
) -> bool:
    columns, predicate = definition
    key = expression_key if expression_key is not None else column
    if key not in columns:
        return False
    position = columns.index(key)
    equality_prefix = all(prefix in equalities for prefix in columns[:position])
    grouping_prefix = (
        expression_key is None
        and group_by_columns is not None
        and column in group_by_columns
        and group_by_columns.index(column) == position
        and tuple(group_by_columns[:position + 1]) == columns[:position + 1]
    )
    if not (equality_prefix or grouping_prefix):
        return False
    return _partial_index_applies(predicate, query_conditions, aliases, table, query_alias)


def _literal_string(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _orm_index_fields(call: ast.Call, *, skip_first_arg: bool) -> tuple[str, ...]:
    values = call.args[1:] if skip_first_arg else call.args
    fields = [field for value in values if (field := _literal_string(value))]
    for keyword in call.keywords:
        if keyword.arg == "fields" and isinstance(keyword.value, (ast.List, ast.Tuple)):
            fields.extend(field for value in keyword.value.elts if (field := _literal_string(value)))
    return tuple(field.lower() for field in fields)


def _python_orm_models(
    repo: Path, files: list[Path]
) -> tuple[dict[str, tuple[str, list[tuple[str, ...]]] | None], list[str]]:
    """Map explicitly named SQLAlchemy/Django models to tables and model indexes."""
    models: dict[str, tuple[str, list[tuple[str, ...]]]] = {}
    skipped: list[str] = []
    parsed_files = 0
    parsed_bytes = 0
    for path in files:
        if path.suffix.lower() != ".py":
            continue
        if parsed_files >= _MAX_ORM_FILES:
            skipped.append(f"ORM index review was capped at {_MAX_ORM_FILES} Python files")
            break
        try:
            size = path.stat().st_size
        except OSError:
            skipped.append(f"{path.relative_to(repo).as_posix()}: could not stat ORM model source")
            continue
        if size > _MAX_FILE_BYTES:
            skipped.append(f"{path.relative_to(repo).as_posix()}: ORM model source exceeds the {_MAX_FILE_BYTES}-byte limit")
            continue
        if parsed_bytes + size > _MAX_ORM_TOTAL_BYTES:
            skipped.append(f"ORM index review was capped at {_MAX_ORM_TOTAL_BYTES} total Python source bytes")
            break
        source = read_text_or_none(path, max_bytes=_MAX_FILE_BYTES)
        if source is None:
            skipped.append(f"{path.relative_to(repo).as_posix()}: ORM model source could not be read")
            continue
        parsed_files += 1
        parsed_bytes += size
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError, RecursionError):
            skipped.append(f"{path.relative_to(repo).as_posix()}: Python source could not be parsed for ORM models")
            continue
        for model in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)):
            table_name: str | None = None
            indexes: list[tuple[str, ...]] = []
            assignments = [node for node in model.body if isinstance(node, (ast.Assign, ast.AnnAssign))]
            meta = next((node for node in model.body if isinstance(node, ast.ClassDef) and node.name == "Meta"), None)
            if meta is not None:
                assignments.extend(node for node in meta.body if isinstance(node, (ast.Assign, ast.AnnAssign)))
            for assignment in assignments:
                targets = assignment.targets if isinstance(assignment, ast.Assign) else [assignment.target]
                value = assignment.value
                names = {target.id for target in targets if isinstance(target, ast.Name)}
                if "__tablename__" in names or (meta is not None and "db_table" in names):
                    table_name = _literal_string(value)
                if meta is not None and "indexes" in names and isinstance(value, (ast.List, ast.Tuple)):
                    for entry in value.elts:
                        if not isinstance(entry, ast.Call) or not isinstance(entry.func, ast.Attribute) or entry.func.attr != "Index":
                            continue
                        fields = _orm_index_fields(entry, skip_first_arg=True)
                        if fields:
                            indexes.append(tuple(field.lower() for field in fields))
                if "__table_args__" in names and isinstance(value, (ast.List, ast.Tuple)):
                    for entry in value.elts:
                        if not isinstance(entry, ast.Call) or not isinstance(entry.func, ast.Name):
                            continue
                        if entry.func.id == "Index":
                            fields = _orm_index_fields(entry, skip_first_arg=True)
                            if fields:
                                indexes.append(tuple(field.lower() for field in fields))
                field_name = next(iter(names), None)
                if field_name and isinstance(value, ast.Call):
                    func_name = value.func.attr if isinstance(value.func, ast.Attribute) else value.func.id if isinstance(value.func, ast.Name) else ""
                    if func_name in {"Column", "mapped_column", "IntegerField", "CharField", "TextField", "BooleanField", "DateTimeField", "ForeignKey", "UUIDField"}:
                        indexed = any(
                            keyword.arg in {"index", "db_index", "primary_key", "unique"}
                            and isinstance(keyword.value, ast.Constant)
                            and keyword.value.value is True
                            for keyword in value.keywords
                        )
                        if indexed:
                            indexes.append((field_name.lower(),))
            if table_name:
                table = table_name.split(".")[-1].lower()
                existing = models.get(model.name)
                if model.name in models and existing is None:
                    continue
                if existing is not None and existing[0] != table:
                    models[model.name] = None
                    skipped.append(f"{model.name}: ambiguous ORM model name maps to multiple tables")
                elif existing is not None:
                    merged = list(dict.fromkeys([*existing[1], *indexes]))
                    models[model.name] = (table, merged)
                else:
                    models[model.name] = (table, indexes)
    return models, skipped


def _python_orm_findings(
    text: str,
    rel: str,
    models: dict[str, tuple[str, list[tuple[str, ...]]]],
    indexes: dict[str, list[_IndexDefinition]],
) -> list[dict]:
    findings = []
    for pattern, is_django in ((_DJANGO_QUERY, True), (_SQLALCHEMY_QUERY, False)):
        for match in pattern.finditer(text):
            model_name = match.group("model")
            model_mapping = models.get(model_name)
            if model_mapping is None:
                continue
            table = model_mapping[0]
            table_indexes = indexes.get(table, [])
            candidates: set[str] = set()
            equalities: set[str] = set()
            if is_django:
                for method in _SQLALCHEMY_METHOD.finditer(match.group("chain")):
                    method_name, args = method.group("method").lower(), method.group("args")
                    if method_name == "order_by":
                        candidates.update(next((group for group in item if group), "").lower() for item in _ORDER_FIELDS.findall(args))
                        continue
                    filter_fields = {field.split("__", 1)[0].lower() for field in _DJANGO_FIELDS.findall(args)}
                    candidates.update(filter_fields)
                    if method_name == "filter":
                        equalities.update(
                            field.lower() for field in _DJANGO_FIELDS.findall(args)
                            if "__" not in field
                        )
            else:
                for method in _SQLALCHEMY_METHOD.finditer(match.group("chain")):
                    method_name, args = method.group("method").lower(), method.group("args")
                    if method_name == "order_by":
                        candidates.update(next((group for group in item if group), "").lower() for item in _ORDER_FIELDS.findall(args))
                        continue
                    keyword_fields = {field.lower() for field in _DJANGO_FIELDS.findall(args)}
                    expression_fields = {field.lower() for field in _SQLALCHEMY_FIELDS.findall(args)}
                    candidates.update(keyword_fields | expression_fields)
                    if method_name == "filter_by":
                        equalities.update(keyword_fields)
                    else:
                        equalities.update(field.lower() for field in _SQLALCHEMY_EQUALITIES.findall(args))
            line = text.count("\n", 0, match.start()) + 1
            for column in sorted(candidates):
                if any(
                    _index_covers_column(index, column, None, equalities, [], {}, table, None)
                    for index in table_indexes
                ):
                    continue
                findings.append({
                    "tool": "schema_indexes",
                    "rule_id": "missing-index-for-orm-filter",
                    "severity": "minor",
                    "type": "code_smell",
                    "path": rel,
                    "line": line,
                    "message": (
                        f"ORM query filters or sorts on {table}.{column}, but no index for that column "
                        "was found in local SQL or explicitly named ORM schema declarations. "
                        "Confirm with the production schema and query plan."
                    ),
                })
    return findings


def _candidate_sql_files(repo: Path) -> list[Path]:
    result: list[Path] = []
    excluded = excluded_dir_names(repo)
    for current, dirs, files in os.walk(repo, followlinks=False):
        dirs[:] = [name for name in dirs if name not in excluded and not (Path(current) / name).is_symlink()]
        for name in files:
            path = Path(current) / name
            if path.is_symlink() or path.suffix.lower() not in _QUERY_SUFFIXES:
                continue
            result.append(path)
            if len(result) >= _MAX_FILES:
                return result
    return result


def _query_segments(path: Path, text: str) -> list[tuple[str, int]]:
    """Return SQL text segments and their original source offsets."""
    if path.suffix.lower() in _SQL_SUFFIXES:
        return [(text, 0)]
    result = []
    for literal in _STRING_LITERAL.finditer(text):
        raw = literal.group(0)
        if raw.startswith(('"""', "'''")):
            start, end = 3, -3
        else:
            start, end = 1, -1
        value = raw[start:end]
        if re.search(r"\bSELECT\b", value, re.I):
            result.append((value, literal.start() + start))
    return result


def check_schema_indexes(repo_path: Path) -> dict:
    repo = Path(repo_path).resolve()
    files = _candidate_sql_files(repo)
    sql_files = [path for path in files if path.suffix.lower() in _SQL_SUFFIXES]
    catalog = _index_catalog(repo, sql_files)
    orm_models, skipped = _python_orm_models(repo, files)
    for model_mapping in orm_models.values():
        if model_mapping is None:
            continue
        table, model_indexes = model_mapping
        catalog.setdefault(table, []).extend((index, None) for index in model_indexes)
    findings = []
    if not catalog and not orm_models:
        return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped[:100]}
    for path in files:
        text = read_text_or_none(path, max_bytes=_MAX_FILE_BYTES)
        if text is None:
            skipped.append(f"{path.relative_to(repo).as_posix()}: SQL/query source could not be read")
            continue
        rel = path.relative_to(repo).as_posix()
        if any(part.lower() in {"migrations", "migration", "alembic", "versions"} for part in path.relative_to(repo).parts[:-1]):
            continue
        for segment, segment_offset in _query_segments(path, text):
            segment = _mask_sql_comments(segment)
            for match in _QUERY.finditer(segment):
              table = _identifier(match.group(1))
              if table not in catalog:
                  continue
              aliases = {table: table}
              if match.group(2):
                  aliases[_identifier(match.group(2))] = table
              for joined in _JOIN_REFERENCE.finditer(match.group(3)):
                  joined_table = _identifier(joined.group(1))
                  if joined_table in catalog:
                      aliases[joined_table] = joined_table
                      if joined.group(2):
                          aliases[_identifier(joined.group(2))] = joined_table
              tail = match.group(3)
              candidates: list[tuple[str, str | None, bool, str | None]] = []
              query_conditions = [clause.group(1) for clause in _PREDICATE.finditer(tail)]
              group_by_by_table: dict[str, list[str]] = {}
              equalities_by_table: dict[str, set[str]] = {}
              for clause in _PREDICATE.finditer(tail):
                  # An equality on only one side of OR does not constrain every
                  # row, so it cannot safely satisfy a composite index prefix
                  # for another filter, sort, or GROUP BY column.
                  equality_applies_to_all_rows = not re.search(r"\bOR\b", clause.group(1), re.I)
                  for col in _COLUMN.finditer(clause.group(1)):
                      qualifier = _identifier(col.group("qual")) if col.group("qual") else None
                      column = _identifier(col.group("col"))
                      is_equality = col.group("op") == "="
                      candidates.append((column, qualifier, is_equality, None))
                      candidate_table = aliases.get(qualifier) if qualifier is not None else table
                      if equality_applies_to_all_rows and is_equality and candidate_table in catalog:
                          equalities_by_table.setdefault(candidate_table, set()).add(column)
                  for expression in _FUNCTION_PREDICATE.finditer(clause.group(1)):
                      qualifier = _identifier(expression.group("qual")) if expression.group("qual") else None
                      expression_key = _function_index_key(expression.group("function"), expression.group("column"))
                      is_equality = expression.group("op") == "="
                      candidates.append((
                          _identifier(expression.group("column")),
                          qualifier,
                          is_equality,
                          expression_key,
                      ))
                      candidate_table = aliases.get(qualifier) if qualifier is not None else table
                      if equality_applies_to_all_rows and is_equality and candidate_table in catalog:
                          equalities_by_table.setdefault(candidate_table, set()).add(expression_key)
              for group in _GROUP_BY.finditer(tail):
                  for part in group.group(1).split(","):
                      group_column = _GROUP_COLUMN.fullmatch(part)
                      if group_column is None:
                          continue
                      qualifier = _identifier(group_column.group("qual")) if group_column.group("qual") else None
                      column = _identifier(group_column.group("col"))
                      candidates.append((column, qualifier, False, None))
                      candidate_table = aliases.get(qualifier) if qualifier is not None else table
                      if candidate_table in catalog:
                          group_by_by_table.setdefault(candidate_table, []).append(column)
              for order in _ORDER_BY.finditer(tail):
                  for part in order.group(1).split(","):
                      match_column = re.match(rf"\s*(?:(?P<qual>{_IDENT})\.)?(?P<col>{_IDENT})", part)
                      if match_column:
                          qualifier = _identifier(match_column.group("qual")) if match_column.group("qual") else None
                          candidates.append((_identifier(match_column.group("col")), qualifier, False, None))
              query_offset = segment_offset + match.start()
              line = text.count("\n", 0, query_offset) + 1
              for column, qualifier, _equality, expression_key in candidates:
                  candidate_table = aliases.get(qualifier) if qualifier is not None else table
                  if candidate_table not in catalog:
                      continue
                  equalities = equalities_by_table.get(candidate_table, set())
                  if any(
                      _index_covers_column(
                          index,
                          column,
                          expression_key,
                          equalities,
                          query_conditions,
                          aliases,
                          candidate_table,
                          qualifier,
                          group_by_by_table.get(candidate_table),
                      )
                      for index in catalog[candidate_table]
                  ):
                      continue
                  findings.append({
                      "tool": "schema_indexes",
                      "rule_id": "missing-index-for-sql-filter",
                      "severity": "minor",
                      "type": "code_smell",
                      "path": rel,
                      "line": line,
                      "message": f"SQL filters or sorts on {candidate_table}.{column}, but no index for that column was found in local CREATE TABLE/CREATE INDEX SQL files. Confirm with the production schema and query plan.",
                  })
        if path.suffix.lower() == ".py":
            findings.extend(_python_orm_findings(text, rel, orm_models, catalog))
    unique = {(item["path"], item["line"], item["message"]): item for item in findings}
    return {"checked": True, "reason": None, "findings": list(unique.values()), "tools_skipped": skipped[:100]}
