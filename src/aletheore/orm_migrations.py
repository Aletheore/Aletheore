"""ORM-native migration parsing: Django, Rails, and Alembic.

`schema_map.py`'s `extract_schema` only ever reads raw `.sql` files. Django
migrations are `.py`, Rails migrations are `.rb`, Alembic migrations are
`.py` too - none of them are `.sql`, so a repository using any of these
three (all three are explicitly recognized ORMs in `scanner/detect.py`'s
`DB_ORM_MARKERS_PY`, and their migration directories are hardcoded special
cases in `_detect_migration_directories`) previously produced a schema
that silently looked identical to "no schema at all."

This module produces the same event shapes `schema_map.py`'s replay loop
already merges (`create_table` / `add_column` / `create_index` /
`remove_column` / `alter_column` / `rename_column` / `remove_table` /
`rename_table` / `remove_index` / `raw_sql` / `unsupported`), but
pre-built rather than raw SQL text - each ORM's own call syntax is walked
directly with tree-sitter rather than routed through the SQL tokenizer,
since none of these three is SQL. The one exception is `raw_sql`: Django's
`RunSQL`, Alembic's `op.execute`, and Rails' `execute` all accept a literal
SQL string, which is handed to schema_map.py's own Postgres parser and
replayed exactly like a real `.sql` file's statement - not re-implemented
here.

Scope, deliberately narrower than each framework's full DSL, mirroring
schema_map.py's own restraint: model every operation with a clear,
unambiguous DDL meaning; record anything else as `unsupported` rather
than guess. What's still `unsupported`, and why each one specifically:

- Django: `RunPython` (arbitrary code - not statically modelable) is
  recorded, not modeled. Every other operation this module doesn't
  explicitly model - the legacy `AlterModelOptions`/`AlterUniqueTogether`/
  `AlterModelTable` APIs (superseded by `Meta.constraints`/per-field
  `db_column`) as well as newer ones like `AddConstraint`/
  `RemoveConstraint`/`AlterIndexTogether`/`AlterOrderWithRespectTo`/
  `SeparateDatabaseAndState` - is caught by a catch-all and recorded as
  `unsupported` too, rather than silently dropped; `ManyToManyField` (an
  implicit through-table this module does not construct) likewise falls
  through to that catch-all. Everything else - `CreateModel`, `AddField`,
  `RemoveField`, `AlterField`, `RenameField`, `DeleteModel`, `RenameModel`,
  `AddIndex`, `RemoveIndex`, `RunSQL` - is modeled, including the implicit
  `id` primary key Django adds when no field is marked `primary_key=True`.
  Table names follow Django's default `<app_label>_<model>` convention
  (app_label taken from the migration file's own app directory); an
  explicit `Meta.db_table` override on `CreateModel` itself is not read.
- Rails: `db/schema.rb` is read when it exists, and then only migrations
  newer than its version are replayed on top; without it, every migration is
  replayed. `db/structure.sql` is not read. `create_join_table` (the implicit join-table name follows a
  real but fiddlier alphabetical-pluralization rule not worth the added
  surface) and `remove_foreign_key` (relations are not individually
  addressable for removal without risking dropping the wrong one when a
  table has more than one FK to the same target) are recorded, not
  modeled. Everything else - `create_table`/`change_table` blocks,
  `t.<type>`/`t.references`/`t.belongs_to`/`t.timestamps`, standalone
  `add_column`/`remove_column`/`rename_column`/`change_column`/
  `change_column_null`/`change_column_default`/`add_index`/`remove_index`/
  `add_foreign_key`/`add_reference`/`add_belongs_to`/`drop_table`/
  `rename_table`/`execute` - is modeled. Any Ruby method call that isn't a
  recognized Rails migration DSL method (`_RAILS_KNOWN_METHODS`) is
  silently ignored rather than flagged, so a seed-data helper or a
  `reversible`/`say` wrapper doesn't drown real findings in noise.
  Pluralization (for `references`'/`belongs_to`'s/`add_reference`'s
  implied target table) is a simple regular-noun heuristic, not a full
  inflector - irregular plurals (`person` -> `people`) resolve wrong.
- Alembic: `op.drop_constraint`/`op.create_check_constraint`/
  `op.create_unique_constraint`/`op.create_primary_key` (constraint
  identity is not tracked precisely enough on relations/columns to
  resolve which one is affected) are recorded, not modeled - both as
  top-level `op.*` calls and as `batch_op.*` calls inside a `with
  op.batch_alter_table(table) as batch_op:` block (the standard pattern
  for SQLite, which can't do most `ALTER TABLE` directly - `batch_op`'s
  methods have the same argument shape as their `op.*` counterparts minus
  the table name, implied by the enclosing `with`). Every other operation
  this module doesn't explicitly model, at either call shape, is likewise
  caught by a catch-all and recorded as `unsupported` rather than
  silently dropped - except `op.f(...)`/`op.get_bind()`/`op.get_context()`/
  `op.inline_literal(...)`, real Alembic calls with no DDL meaning of
  their own (naming-convention/introspection helpers), which are ignored
  entirely rather than flagged, matching how an unrecognized Rails DSL
  call is ignored rather than flagged. Everything else - `op.create_table`,
  `op.add_column`, `op.create_index`, `op.create_foreign_key` (plus an
  inline `sa.ForeignKey(...)`/`sa.ForeignKeyConstraint(...)` inside
  either), `op.drop_table`, `op.drop_column`, `op.alter_column`,
  `op.drop_index`, `op.rename_table`, `op.execute` - is modeled, at both
  call shapes. Only statements inside `def upgrade():` are read;
  `downgrade()` is ignored. Files are read in the order of their
  `revision`/`down_revision` chain (see `alembic_order`), not of their names.
"""

from __future__ import annotations

import re
from pathlib import Path

from aletheore.safe_io import read_bytes_or_none

from tree_sitter import Node, Parser

from aletheore.scanner.graph import PHP_LANGUAGE, PY_LANGUAGE, RUBY_LANGUAGE

_DJANGO_SNIFF_MARKERS = (b"django.db", b"migrations.Migration")

_DJANGO_PK_FIELD_TYPES = {"AUTOFIELD", "BIGAUTOFIELD", "SMALLAUTOFIELD"}
# FLEXIBLEFOREIGNKEY: Sentry's own field (sentry/db/models/fields/foreignkey.py)
# is a thin `django.db.models.ForeignKey` subclass (only defaults on_delete) -
# a real DB-level FK constraint, verified by reading its source. Deliberately
# NOT included: Sentry's HybridCloudForeignKey, which looks similar by name
# but its own docstring confirms it is "just a dumb BigIntegerField" with no
# real integrity constraint - modeling it as a relation would fabricate a
# constraint that does not exist in the schema.
_DJANGO_RELATION_FIELD_TYPES = {"FOREIGNKEY", "ONETOONEFIELD", "FLEXIBLEFOREIGNKEY"}
# Genuinely unmodelable (RunPython: arbitrary code) or metadata-only with no
# DB-shape effect (AlterModelOptions covers things like `ordering`/
# `verbose_name`; AlterUniqueTogether/AlterModelTable are legacy Django <2.2
# APIs superseded by Meta.constraints/db_table on the field itself, rare
# enough in real migrations that modeling them is not worth the added
# surface - still recorded, not silently dropped).
_DJANGO_UNSUPPORTED_OPS = {
    "AlterModelOptions", "AlterUniqueTogether", "RunPython", "AlterModelTable",
}

_RAILS_TYPE_METHODS = {
    "string", "text", "integer", "bigint", "float", "decimal", "numeric",
    "datetime", "timestamp", "time", "date", "binary", "boolean", "json",
    "jsonb", "uuid",
    # Database-specific types and generated columns.
    "virtual", "enum", "citext", "hstore", "inet", "cidr", "macaddr", "tsvector",
    "timestamptz", "interval", "money", "xml", "bit", "bit_varying", "ltree", "vector",
    "point", "geometry", "geography", "st_point", "tsrange", "tstzrange", "daterange",
    "int4range", "int8range", "numrange", "blob", "tinyblob", "mediumblob", "longblob",
    "tinytext", "mediumtext", "longtext", "unsigned_integer", "unsigned_bigint",
}
# create_join_table's implicit table name follows a real but fiddlier rule
# (the two model names, alphabetically sorted, pluralized, underscore-
# joined) - real and common enough to name explicitly rather than silently
# drop, not common enough to be worth the added surface here.
_RAILS_UNSUPPORTED_METHODS = {"create_join_table"}
# The full set of recognized Rails migration DSL methods (modeled ones plus
# the unsupported ones above) - anything else encountered is ordinary Ruby
# (a seed-data helper, `reversible`/`up_only` wrappers, `say`, application
# code) and must be silently ignored, not flagged, or every migration file
# would drown in false "unsupported" noise for non-schema calls.
_RAILS_KNOWN_METHODS = _RAILS_UNSUPPORTED_METHODS | {
    "create_table", "add_column", "add_index", "add_foreign_key",
    "remove_column", "drop_table", "rename_column", "rename_table",
    "change_column", "remove_index", "change_table", "remove_foreign_key",
    "change_column_null", "change_column_default", "execute",
    "add_reference", "add_belongs_to",
}

# create_check_constraint/create_unique_constraint/create_primary_key share
# drop_constraint's own reason for staying unmodeled: constraint identity
# isn't tracked precisely enough on relations/columns to resolve which one
# is affected.
_ALEMBIC_UNSUPPORTED_OPS = {
    "drop_constraint", "create_check_constraint", "create_unique_constraint",
    "create_primary_key",
}

# Real `op.*` calls with no DDL meaning of their own - naming-convention/
# introspection helpers, not operations - so the catch-all below must never
# flag them. `op.f(...)` in particular is extremely common: it's how
# `alembic revision --autogenerate`'s default naming convention wraps every
# constraint/index name argument (e.g.
# `op.create_index(op.f('ix_users_email'), 'users', ['email'])`), and
# _py_walk_calls visits it as its own call since it's nested inside another
# op.* call's arguments.
_ALEMBIC_NON_OPERATIONS = {"f", "get_bind", "get_context", "inline_literal"}

# `with op.batch_alter_table("t") as batch_op:` (the standard/required
# pattern for SQLite, which can't do most ALTER TABLE directly) - batch_op's
# own methods have the identical argument shape as their `op.<method>`
# counterparts, minus the table name (implied by the enclosing `with`).
_ALEMBIC_BATCH_UNSUPPORTED_METHODS = {
    "drop_constraint", "create_check_constraint", "create_unique_constraint",
    "create_primary_key",
}

# The methods _alembic_batch_op_events actually models. Real Flash Review
# finding on this PR: a batch_op method that's neither here nor in
# _ALEMBIC_BATCH_UNSUPPORTED_METHODS (e.g. batch_op.add_constraint) fell
# through _alembic_batch_op_events' own `return []` fallback with no event
# and no `unsupported` flag - silently dropped, the exact bug class this
# whole PR exists to fix, just reintroduced for batch mode specifically.
_ALEMBIC_BATCH_METHODS = {
    "add_column", "drop_column", "alter_column", "create_index",
    "drop_index", "create_foreign_key", "execute",
}


def _py_parser() -> Parser:
    parser = Parser()
    parser.language = PY_LANGUAGE
    return parser


def _rb_parser() -> Parser:
    parser = Parser()
    parser.language = RUBY_LANGUAGE
    return parser


def looks_like_django_migration(source: bytes) -> bool:
    return any(marker in source for marker in _DJANGO_SNIFF_MARKERS)


def django_app_label(rel_path: str) -> str:
    """`<app>/migrations/0001_initial.py` -> `app`."""
    parts = Path(rel_path).parts
    try:
        idx = parts.index("migrations")
    except ValueError:
        return parts[0] if parts else ""
    return parts[idx - 1] if idx > 0 else ""


def _django_table_name(app_label: str, model_name: str) -> str:
    return f"{app_label}_{model_name.lower()}"


# ---------------------------------------------------------------------------
# Shared Python call/argument helpers (Django + Alembic)
# ---------------------------------------------------------------------------


def _py_text(node: Node, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode(errors="replace")


def _py_string_text(node: Node, source: bytes) -> str | None:
    if node.type != "string":
        return None
    if any(c.type == "interpolation" for c in node.children):
        return None
    return "".join(
        source[c.start_byte : c.end_byte].decode(errors="replace")
        for c in node.children
        if c.type == "string_content"
    )


def _py_call_name(call: Node, source: bytes) -> str | None:
    """The trailing name of a call's function - `sa.Column(...)` -> `Column`,
    `create_table(...)` -> `create_table`."""
    func = call.child_by_field_name("function")
    if func is None:
        return None
    if func.type == "attribute":
        attr = func.child_by_field_name("attribute")
        return _py_text(attr, source) if attr is not None else None
    if func.type == "identifier":
        return _py_text(func, source)
    return None


def _py_call_receiver(call: Node, source: bytes) -> str | None:
    func = call.child_by_field_name("function")
    if func is None or func.type != "attribute":
        return None
    obj = func.child_by_field_name("object")
    return _py_text(obj, source) if obj is not None else None


def _py_args(call: Node) -> list[Node]:
    args = call.child_by_field_name("arguments")
    if args is None:
        return []
    return list(args.named_children)


def _py_positional(args: list[Node]) -> list[Node]:
    return [a for a in args if a.type != "keyword_argument"]


def _py_kwarg(args: list[Node], name: str, source: bytes) -> Node | None:
    for arg in args:
        if arg.type != "keyword_argument":
            continue
        name_node = arg.child_by_field_name("name")
        if name_node is not None and _py_text(name_node, source) == name:
            return arg.child_by_field_name("value")
    return None


def _py_bool_kwarg(args: list[Node], name: str, source: bytes) -> bool:
    value = _py_kwarg(args, name, source)
    return value is not None and value.type == "true"


def _py_walk_calls(root: Node):
    """Every `call` node under `root`, not descending into nested
    `function_definition`s (used to keep Alembic's upgrade()/downgrade()
    bodies separate)."""
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "call":
            yield node
        for child in reversed(node.children):
            stack.append(child)


def _py_scalar_default(node: Node, source: bytes) -> str | None:
    if node.type == "none":
        return None
    text = _py_text(node, source)
    return text


# ---------------------------------------------------------------------------
# Django
# ---------------------------------------------------------------------------


def _django_resolve_target_table(target_text: str, app_label: str, current_model: str) -> str:
    """`to=` on a ForeignKey/OneToOneField is always a string in Django
    migrations (never a live class reference, to avoid app-loading-order
    issues during replay): "self" (same model), "Model" (same app), or
    "app_label.Model" (cross-app)."""
    if target_text.lower() == "self":
        return _django_table_name(app_label, current_model)
    if "." in target_text:
        target_app, target_model = target_text.split(".", 1)
        return _django_table_name(target_app, target_model)
    return _django_table_name(app_label, target_text)


def _django_column_from_field(
    field_name: str, field_call: Node, source: bytes, rel_path: str, line: int,
    app_label: str = "", current_model: str = "",
) -> tuple[dict, dict | None, str | None]:
    field_type = _py_call_name(field_call, source) or "UNKNOWN"
    args = _py_args(field_call)

    # Real bug found via audit: db_column=... is a real, common Django
    # idiom (legacy-database integration, gradual renames) that overrides
    # the ACTUAL database column name - Django uses it verbatim, ignoring
    # the field's own Python name entirely. This module used to always
    # use field_name (or f"{field_name}_id" for a relation below)
    # regardless, fabricating a column name that doesn't exist in the
    # real database whenever db_column was set - worse than a silent
    # drop, since it's confidently wrong rather than absent.
    db_column_node = _py_kwarg(args, "db_column", source)
    db_column = _py_string_text(db_column_node, source) if db_column_node is not None else None
    # `db_column or ...` would treat an explicit db_column="" as absent via
    # truthiness - Django distinguishes an empty string from an unset
    # value and uses it verbatim regardless (found via Flash Review's own
    # dogfooded review of this PR). `is None` is the real "was db_column
    # given at all" check both here and in the relation case below.
    resolved_name = field_name if db_column is None else db_column

    column = {
        "name": resolved_name,
        "type": field_type.upper(),
        "primary_key": _py_bool_kwarg(args, "primary_key", source),
        "nullable": _py_bool_kwarg(args, "null", source),
        "unique": _py_bool_kwarg(args, "unique", source),
        "default": None,
        "file": rel_path,
        "line": line,
    }
    if db_column_node is not None and db_column_node.type == "none":
        db_column_node = None
    unresolved = None
    db_col_unresolved = (
        f"{field_type}({field_name}) db_column={_py_text(db_column_node, source)} - "
        "db_column could not be statically resolved"
        if db_column_node is not None and db_column is None
        else None
    )
    default_node = _py_kwarg(args, "default", source)
    if default_node is not None:
        column["default"] = _py_scalar_default(default_node, source)
    if column["primary_key"]:
        column["nullable"] = False

    relation = None
    unresolved = None
    if field_type.upper() in _DJANGO_RELATION_FIELD_TYPES:
        target = _py_kwarg(args, "to", source)
        if target is None:
            positional = _py_positional(args)
            target = positional[0] if positional else None
        # `to=` is nearly always a literal string ("self" / "Model" /
        # "app.Model"), but real code also passes an indirection like
        # settings.AUTH_USER_MODEL - not statically resolvable without
        # loading Django settings, so record it rather than fabricate a
        # relation with no real target table.
        target_raw = _py_string_text(target, source) if target is not None else None
        target_text = (
            _django_resolve_target_table(target_raw, app_label, current_model)
            if target_raw
            else None
        )
        on_delete_node = _py_kwarg(args, "on_delete", source)
        on_delete = None
        if on_delete_node is not None:
            on_delete_name = (
                on_delete_node.child_by_field_name("attribute")
                if on_delete_node.type == "attribute"
                else None
            )
            on_delete = _py_text(
                on_delete_name if on_delete_name is not None else on_delete_node, source
            ).upper()
        # db_column (if set) overrides even the relation's own "_id"
        # naming convention - Django never appends "_id" to an explicit
        # db_column, it uses it as the literal column name. Same `is None`
        # check as resolved_name above, same reason: an explicit
        # db_column="" must not be treated as absent via truthiness.
        column["name"] = f"{field_name}_id" if db_column is None else db_column
        # to_field (real bug found via audit, same shape as db_column's
        # own fix above but on the TARGET side instead of the source
        # side): a real, documented Django option for referencing a
        # unique field other than the target model's primary key - a
        # slug/username/UUID-based FK, a real and common pattern, not a
        # rare one. Was hardcoded to "id" unconditionally, so any such FK
        # got a to_column that doesn't exist in the real target table's
        # own schema for that role. Same `is None` reasoning as
        # db_column: an explicit to_field="" must not be treated as
        # absent via truthiness.
        to_field_node = _py_kwarg(args, "to_field", source)
        if to_field_node is not None and to_field_node.type == "none":
            to_field_node = None
        to_field = _py_string_text(to_field_node, source) if to_field_node is not None else None
        if target_text is not None and (to_field_node is None or to_field is not None):
            relation = {
                "from_column": column["name"],
                "to_table": target_text,
                "to_column": "id" if to_field is None else to_field,
                "on_delete": on_delete,
                "file": rel_path,
                "line": line,
            }
        elif target_text is not None:
            unresolved = (
                f"{field_type}({column['name']}) to_field={_py_text(to_field_node, source)} - "
                "relation target column could not be statically resolved"
            )
        else:
            target_text_raw = _py_text(target, source) if target is not None else "?"
            unresolved = (
                f"{field_type}({column['name']}) to={target_text_raw} - "
                "relation target could not be statically resolved"
            )
    if db_col_unresolved is not None:
        unresolved = db_col_unresolved if unresolved is None else f"{unresolved}; {db_col_unresolved}"

    return column, relation, unresolved


def _django_arg(args: list[Node], name: str, index: int, source: bytes) -> Node | None:
    """An operation's argument, given by name or by position (`RemoveField("check", "nick")`)."""
    given = _py_kwarg(args, name, source)
    if given is None:
        positional = _py_positional(args)
        given = positional[index] if len(positional) > index else None
    return given


def _django_model_operations(
    operations_list: Node, source: bytes, rel_path: str, app_label: str
) -> list[dict]:
    events: list[dict] = []

    for op_call in operations_list.named_children:
        if op_call.type != "call":
            continue
        op_name = _py_call_name(op_call, source)
        line = op_call.start_point[0] + 1
        args = _py_args(op_call)

        if op_name == "CreateModel":
            name_node = _py_kwarg(args, "name", source)
            model_name = _py_string_text(name_node, source) if name_node else None
            fields_node = _py_kwarg(args, "fields", source)
            if model_name is None:
                if name_node is not None:
                    events.append(
                        {"kind": "unsupported", "file": rel_path, "line": line,
                         "statement": f"migrations.CreateModel with an unresolved name: {_py_text(name_node, source)}"}
                    )
                continue
            if fields_node is None or fields_node.type != "list":
                continue
            table = _django_table_name(app_label, model_name)
            columns: list[dict] = []
            relations: list[dict] = []
            has_pk = False
            for field_tuple in fields_node.named_children:
                if field_tuple.type != "tuple" or len(field_tuple.named_children) < 2:
                    continue
                fname_node, fcall_node = field_tuple.named_children[0], field_tuple.named_children[1]
                fname = _py_string_text(fname_node, source)
                if fname is None or fcall_node.type != "call":
                    continue
                field_line = field_tuple.start_point[0] + 1
                column, relation, unresolved = _django_column_from_field(
                    fname, fcall_node, source, rel_path, field_line,
                    app_label=app_label, current_model=model_name,
                )
                if column["primary_key"] or (_py_call_name(fcall_node, source) or "").upper() in _DJANGO_PK_FIELD_TYPES:
                    has_pk = True
                columns.append(column)
                if relation is not None:
                    relations.append(relation)
                if unresolved is not None:
                    events.append(
                        {"kind": "unsupported", "file": rel_path, "line": field_line,
                         "statement": unresolved}
                    )
            if not has_pk:
                columns.insert(
                    0,
                    {
                        "name": "id", "type": "AUTOFIELD", "primary_key": True,
                        "nullable": False, "unique": True, "default": None,
                        "file": rel_path, "line": line,
                    },
                )
            events.append(
                {
                    "kind": "create_table", "table": table, "file": rel_path, "line": line,
                    "columns": columns, "relations": relations,
                }
            )
            continue

        if op_name == "AddField":
            model_node = _py_kwarg(args, "model_name", source)
            name_node = _py_kwarg(args, "name", source)
            field_node = _py_kwarg(args, "field", source)
            model_name = _py_string_text(model_node, source) if model_node else None
            fname = _py_string_text(name_node, source) if name_node else None
            if model_name is None or fname is None or field_node is None or field_node.type != "call":
                continue
            table = _django_table_name(app_label, model_name)
            column, relation, unresolved = _django_column_from_field(
                fname, field_node, source, rel_path, line,
                app_label=app_label, current_model=model_name,
            )
            events.append(
                {"kind": "add_column", "table": table, "file": rel_path, "line": line,
                 "column": column, "relation": relation}
            )
            if unresolved is not None:
                events.append(
                    {"kind": "unsupported", "file": rel_path, "line": line, "statement": unresolved}
                )
            continue

        if op_name == "AddIndex":
            model_node = _py_kwarg(args, "model_name", source)
            index_node = _py_kwarg(args, "index", source)
            model_name = _py_string_text(model_node, source) if model_node else None
            if model_name is None or index_node is None or index_node.type != "call":
                continue
            table = _django_table_name(app_label, model_name)
            index_args = _py_args(index_node)
            fields_node = _py_kwarg(index_args, "fields", source)
            field_names = []
            if fields_node is not None and fields_node.type == "list":
                for f in fields_node.named_children:
                    text = _py_string_text(f, source)
                    if text:
                        # A real, documented Django Index feature: a
                        # leading "-" sorts that column descending within
                        # the index (`models.Index(fields=['-created_at',
                        # 'title'])`) - it's DSL syntax for sort
                        # direction, not part of the real column name.
                        # Left unstripped, the recorded "column" doesn't
                        # match anything in the table's own real schema.
                        field_names.append(text.lstrip("-"))
            name_node = _py_kwarg(index_args, "name", source)
            index_name = _py_string_text(name_node, source) if name_node else None
            if not index_name:
                index_name = f"{table}_{'_'.join(field_names) or 'idx'}_idx"
            events.append(
                {"kind": "create_index", "table": table, "name": index_name,
                 "columns": field_names, "unique": False, "file": rel_path, "line": line}
            )
            continue

        if op_name == "RemoveField":
            model_node = _django_arg(args, "model_name", 0, source)
            name_node = _django_arg(args, "name", 1, source)
            model_name = _py_string_text(model_node, source) if model_node else None
            fname = _py_string_text(name_node, source) if name_node else None
            if model_name is None or fname is None:
                continue
            events.append(
                {"kind": "remove_column", "table": _django_table_name(app_label, model_name),
                 "name": fname, "file": rel_path, "line": line, "names_a_field": True}
            )
            continue

        if op_name == "AlterField":
            model_node = _py_kwarg(args, "model_name", source)
            name_node = _py_kwarg(args, "name", source)
            field_node = _py_kwarg(args, "field", source)
            model_name = _py_string_text(model_node, source) if model_node else None
            fname = _py_string_text(name_node, source) if name_node else None
            if model_name is None or fname is None or field_node is None or field_node.type != "call":
                continue
            table = _django_table_name(app_label, model_name)
            column, relation, unresolved = _django_column_from_field(
                fname, field_node, source, rel_path, line,
                app_label=app_label, current_model=model_name,
            )
            events.append(
                {"kind": "alter_column", "table": table, "name": column["name"],
                 "changes": {
                     "type": column["type"], "nullable": column["nullable"],
                     "unique": column["unique"], "default": column["default"],
                 },
                 "file": rel_path, "line": line}
            )
            if relation is not None:
                events.append({"kind": "add_relation", "table": table, "relation": relation,
                                "file": rel_path, "line": line})
            if unresolved is not None:
                events.append(
                    {"kind": "unsupported", "file": rel_path, "line": line, "statement": unresolved}
                )
            continue

        if op_name == "RenameField":
            model_node = _django_arg(args, "model_name", 0, source)
            old_node = _django_arg(args, "old_name", 1, source)
            new_node = _django_arg(args, "new_name", 2, source)
            model_name = _py_string_text(model_node, source) if model_node else None
            old_name = _py_string_text(old_node, source) if old_node else None
            new_name = _py_string_text(new_node, source) if new_node else None
            if model_name is None or old_name is None or new_name is None:
                continue
            events.append(
                {"kind": "rename_column", "table": _django_table_name(app_label, model_name),
                 "old_name": old_name, "new_name": new_name, "file": rel_path, "line": line,
                 "names_a_field": True}
            )
            continue

        if op_name == "DeleteModel":
            name_node = _py_kwarg(args, "name", source)
            if name_node is None:
                positional = _py_positional(args)
                name_node = positional[0] if positional else None
            model_name = _py_string_text(name_node, source) if name_node else None
            if model_name is None:
                continue
            events.append(
                {"kind": "remove_table", "table": _django_table_name(app_label, model_name),
                 "file": rel_path, "line": line}
            )
            continue

        if op_name == "RenameModel":
            old_node = _py_kwarg(args, "old_name", source)
            new_node = _py_kwarg(args, "new_name", source)
            old_name = _py_string_text(old_node, source) if old_node else None
            new_name = _py_string_text(new_node, source) if new_node else None
            if old_name is None or new_name is None:
                continue
            events.append(
                {"kind": "rename_table",
                 "old_table": _django_table_name(app_label, old_name),
                 "new_table": _django_table_name(app_label, new_name),
                 "file": rel_path, "line": line}
            )
            continue

        if op_name == "RemoveIndex":
            model_node = _py_kwarg(args, "model_name", source)
            name_node = _py_kwarg(args, "name", source)
            model_name = _py_string_text(model_node, source) if model_node else None
            index_name = _py_string_text(name_node, source) if name_node else None
            if model_name is None or index_name is None:
                continue
            events.append(
                {"kind": "remove_index", "table": _django_table_name(app_label, model_name),
                 "name": index_name, "file": rel_path, "line": line}
            )
            continue

        if op_name == "RunSQL":
            sql_node = _py_kwarg(args, "sql", source)
            if sql_node is None:
                positional = _py_positional(args)
                sql_node = positional[0] if positional else None
            if sql_node is None:
                events.append(
                    {"kind": "unsupported", "file": rel_path, "line": line,
                     "statement": "migrations.RunSQL(...) called with no resolvable sql argument"}
                )
                continue
            # `sql=` is a single string or a list of (query,) / (query, params)
            # entries - RunSQL replays them in order, same as separate
            # statements in one .sql file would.
            statements: list[str] = []
            list_reported_unsupported = False
            if sql_node.type == "string":
                text = _py_string_text(sql_node, source)
                if text:
                    statements.append(text)
            elif sql_node.type == "list":
                for entry in sql_node.named_children:
                    target = entry.named_children[0] if entry.type == "tuple" and entry.named_children else entry
                    text = _py_string_text(target, source)
                    if text:
                        statements.append(text)
                    elif text is None and entry.type != "comment":
                        list_reported_unsupported = True
                        events.append(
                            {"kind": "unsupported", "file": rel_path, "line": entry.start_point[0] + 1,
                             "statement": f"migrations.RunSQL(...) list entry with an unresolved sql argument: {_py_text(target, source)}"}
                        )
            if statements:
                events.append(
                    {"kind": "raw_sql", "sql": "\n".join(statements), "file": rel_path, "line": line}
                )
            elif not list_reported_unsupported:
                # Real gap found via audit: a non-literal sql argument (a
                # module-level constant, a variable, an f-string, a
                # function call) - a common real style for keeping
                # migration files readable - previously fell through this
                # `continue` with nothing recorded at all, even though
                # RunSQL is a "modeled" op whose whole point is that it
                # must never silently vanish (see this module's own
                # docstring). Flagged as unsupported instead, with the
                # real unresolved expression text, same as every other
                # can't-statically-resolve case in this file.
                events.append(
                    {"kind": "unsupported", "file": rel_path, "line": line,
                     "statement": f"migrations.RunSQL(...) with an unresolved sql argument: {_py_text(sql_node, source)}"}
                )
            continue

        if op_name is None:
            continue

        # Anything that reached here wasn't handled by any modeled branch
        # above (each of which ends in `continue`) - flag it as unsupported
        # rather than silently dropping it. This covers both the explicitly
        # named ops in _DJANGO_UNSUPPORTED_OPS and any other real Django
        # operation this module doesn't yet model (e.g. AddConstraint,
        # RemoveConstraint, AlterIndexTogether, AlterOrderWithRespectTo,
        # SeparateDatabaseAndState) - a silent drop here would make a
        # migration with real DB-shape effects look identical to a no-op.
        # The receiver is read from the real call, not assumed to be
        # `migrations` - a custom Operation subclass imported under its own
        # module alias (e.g. `custom.AddIndexConcurrently(...)`, common for
        # django.contrib.postgres.operations and hand-rolled Operation
        # subclasses) would otherwise get an invented `migrations.` prefix
        # in a statement that's supposed to be a real, grounded citation.
        receiver = _py_call_receiver(op_call, source) or "migrations"
        events.append(
            {"kind": "unsupported", "file": rel_path, "line": line,
             "statement": f"{receiver}.{op_name}(...) not modeled"}
        )

    return events


def django_events_from_source(source: bytes, rel_path: str) -> list[dict]:
    """One Django migration file's real DDL events, from its raw source
    bytes - the single-file primitive extract_django_migrations' directory
    scan is built on, also used directly by Flash Review (see
    scan_worker/flash_review.py's schema/endpoint context). Does not gate
    on looks_like_django_migration - the caller already knows this is a
    Django migration file (it came from a real migration_directories
    entry during a full scan, or matched an app's migrations/ layout in
    Flash Review); re-sniffing here would just risk a false negative on a
    file the caller already identified correctly.
    """
    app_label = django_app_label(rel_path)
    parser = _py_parser()
    tree = parser.parse(source)
    events: list[dict] = []
    # `operations = [...]` is a module-level assignment inside the
    # Migration class body, found by walking assignments rather than
    # calls.
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type == "assignment":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if (
                left is not None and left.type == "identifier"
                and _py_text(left, source) == "operations"
                and right is not None and right.type == "list"
            ):
                events.extend(_django_model_operations(right, source, rel_path, app_label))
                continue
        stack.extend(reversed(node.children))
    return events


def extract_django_migrations(
    repo_path: Path, migration_directories: list[str]
) -> tuple[list[dict], list[str]]:
    """Every Django-style `.py` migration under the given directories.

    Only directories that both match the generic `migrations` marker (not
    `alembic/versions` or `db/migrate`, which are handled separately) and
    whose files actually look like Django migrations are read - a
    `migrations/` directory belonging to some other tool should not be
    mis-parsed as Django.
    """
    events: list[dict] = []
    sources: list[str] = []
    files: list[Path] = []
    for directory in migration_directories:
        if directory in ("alembic/versions", "db/migrate"):
            continue
        base = repo_path / directory
        if not base.is_dir():
            continue
        for candidate in base.glob("*.py"):
            if candidate.is_symlink() or not candidate.is_file() or candidate.name == "__init__.py":
                continue
            files.append(candidate)

    for path in sorted(files, key=lambda p: p.relative_to(repo_path).as_posix()):
        rel_path = path.relative_to(repo_path).as_posix()
        source = read_bytes_or_none(path)
        if source is None:
            continue
        if not looks_like_django_migration(source):
            continue
        sources.append(rel_path)
        events.extend(django_events_from_source(source, rel_path))

    return events, sources


# ---------------------------------------------------------------------------
# Alembic
# ---------------------------------------------------------------------------


def _py_unwrap_op_f(node: Node, source: bytes) -> Node:
    """`op.f(<string>)` wraps a naming-convention string with no semantic
    effect beyond being that string - real Alembic autogenerate output
    routinely wraps index/constraint name arguments this way (e.g.
    `op.create_index(op.f('ix_users_email'), 'users', ['email'])`).
    Unwrap it so the plain string-literal extraction below still resolves
    the real name instead of silently failing on a `call` node it doesn't
    recognize as a string."""
    if (
        node.type == "call" and _py_call_receiver(node, source) == "op"
        and _py_call_name(node, source) == "f"
    ):
        inner = _py_positional(_py_args(node))
        if inner:
            return inner[0]
    return node


def _alembic_column_from_call(
    col_call: Node, source: bytes, rel_path: str, line: int
) -> tuple[dict | None, dict | None]:
    args = _py_args(col_call)
    positional = _py_positional(args)
    if not positional:
        return None, None
    name = _py_string_text(positional[0], source)
    if name is None:
        return None, None

    col_type = "UNKNOWN"
    relation = None
    for arg in positional[1:]:
        if arg.type != "call":
            continue
        call_name = _py_call_name(arg, source) or ""
        if call_name == "ForeignKey":
            fk_args = _py_positional(_py_args(arg))
            target = _py_string_text(fk_args[0], source) if fk_args else None
            if target and "." in target:
                to_table, to_column = target.rsplit(".", 1)
                relation = {
                    "from_column": name, "to_table": to_table, "to_column": to_column,
                    "on_delete": None, "file": rel_path, "line": line,
                }
        elif col_type == "UNKNOWN":
            col_type = call_name.upper()

    column = {
        "name": name, "type": col_type,
        "primary_key": _py_bool_kwarg(args, "primary_key", source),
        "nullable": not _py_bool_kwarg(args, "primary_key", source),
        "unique": _py_bool_kwarg(args, "unique", source),
        "default": None,
        "file": rel_path, "line": line,
    }
    nullable_kw = _py_kwarg(args, "nullable", source)
    if nullable_kw is not None:
        column["nullable"] = nullable_kw.type == "true"
    default_node = _py_kwarg(args, "server_default", source) or _py_kwarg(args, "default", source)
    if default_node is not None:
        column["default"] = _py_scalar_default(default_node, source)

    return column, relation


def _collect_batch_alter_table_scopes(root: Node, source: bytes) -> dict[tuple[int, int], str]:
    """Every `batch_op.<method>(...)` call's own (start_byte, end_byte) ->
    the table name its enclosing `with op.batch_alter_table(table) as
    batch_op:` names. Byte range, not node identity, is the key - repeated
    tree walks over the same tree can hand back distinct Node wrapper
    objects for the same underlying node, so `id(node)` is not a safe key
    here, only its span is."""
    scopes: dict[tuple[int, int], str] = {}
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "with_statement":
            clause = next((c for c in node.named_children if c.type == "with_clause"), None)
            block = next((c for c in node.named_children if c.type == "block"), None)
            if clause is not None and block is not None:
                for item in clause.named_children:
                    if item.type != "with_item" or not item.named_children:
                        continue
                    inner = item.named_children[0]
                    call_node, alias_node = None, None
                    if inner.type == "as_pattern" and len(inner.named_children) >= 2:
                        call_node, alias_node = inner.named_children[0], inner.named_children[1]
                    elif inner.type == "call":
                        call_node = inner
                    if (
                        call_node is None or call_node.type != "call" or alias_node is None
                        or _py_call_receiver(call_node, source) != "op"
                        or _py_call_name(call_node, source) != "batch_alter_table"
                    ):
                        continue
                    table_args = _py_positional(_py_args(call_node))
                    table = _py_string_text(table_args[0], source) if table_args else None
                    alias = _py_text(alias_node, source)
                    if not table or not alias:
                        continue
                    for inner_call in _py_walk_calls(block):
                        if _py_call_receiver(inner_call, source) == alias:
                            scopes[(inner_call.start_byte, inner_call.end_byte)] = table
        for child in node.children:
            stack.append(child)
    return scopes


def _alembic_batch_op_events(
    method: str, table: str, positional: list[Node], args: list[Node],
    source: bytes, rel_path: str, line: int,
) -> list[dict]:
    """One `batch_op.<method>(...)` call, translated to the same event
    shapes `_alembic_upgrade_events` emits for the equivalent top-level
    `op.<method>(table, ...)` call - batch_op's methods have an identical
    argument shape minus the table name, which is already known here."""
    if method == "add_column":
        if not positional or positional[0].type != "call":
            return []
        column, relation = _alembic_column_from_call(positional[0], source, rel_path, line)
        if column is None:
            return []
        return [{"kind": "add_column", "table": table, "file": rel_path, "line": line,
                 "column": column, "relation": relation}]

    if method == "drop_column":
        if not positional:
            return []
        col_name = _py_string_text(positional[0], source)
        if not col_name:
            return []
        return [{"kind": "remove_column", "table": table, "name": col_name,
                 "file": rel_path, "line": line}]

    if method == "alter_column":
        if not positional:
            return []
        col_name = _py_string_text(positional[0], source)
        if not col_name:
            return []
        events: list[dict] = []
        # A real, documented Alembic idiom - alter_column's new_column_name
        # kwarg renames a column, the same operation as a standalone
        # op.rename_column would be if Alembic had one (it doesn't; this
        # is the only way to rename via op.*). Without checking for it,
        # a pure rename (new_column_name with no type_/nullable/
        # server_default change alongside it) produced zero events at
        # all - not just an imprecise one, completely invisible - and a
        # rename combined with another real change (e.g. nullable=False)
        # still applied that other change but silently kept the column
        # under its old name in the tracked schema forever. Confirmed by
        # direct execution against the real function before fixing.
        new_name_kw = _py_kwarg(args, "new_column_name", source)
        new_name = _py_string_text(new_name_kw, source) if new_name_kw is not None else None
        if new_name:
            events.append(
                {"kind": "rename_column", "table": table, "old_name": col_name,
                 "new_name": new_name, "file": rel_path, "line": line}
            )
            col_name = new_name
        changes: dict = {}
        type_kw = _py_kwarg(args, "type_", source)
        if type_kw is not None and type_kw.type == "call":
            changes["type"] = (_py_call_name(type_kw, source) or "UNKNOWN").upper()
        nullable_kw = _py_kwarg(args, "nullable", source)
        if nullable_kw is not None:
            changes["nullable"] = nullable_kw.type == "true"
        default_kw = _py_kwarg(args, "server_default", source)
        if default_kw is not None:
            changes["default"] = _py_scalar_default(default_kw, source)
        if changes:
            events.append(
                {"kind": "alter_column", "table": table, "name": col_name,
                 "changes": changes, "file": rel_path, "line": line}
            )
        return events

    if method == "create_index":
        if not positional:
            return []
        index_name = _py_string_text(_py_unwrap_op_f(positional[0], source), source)
        if not index_name:
            return []
        cols_node = positional[1] if len(positional) > 1 else None
        columns = []
        if cols_node is not None and cols_node.type == "list":
            columns = [c for c in (_py_string_text(n, source) for n in cols_node.named_children) if c]
        unique = _py_bool_kwarg(args, "unique", source)
        return [{"kind": "create_index", "table": table, "name": index_name,
                 "columns": columns, "unique": unique, "file": rel_path, "line": line}]

    if method == "drop_index":
        if not positional:
            return []
        index_name = _py_string_text(_py_unwrap_op_f(positional[0], source), source)
        if not index_name:
            return []
        return [{"kind": "remove_index", "table": table, "name": index_name,
                 "file": rel_path, "line": line}]

    if method == "create_foreign_key":
        # batch_op.create_foreign_key(constraint_name, referent_table, local_cols, remote_cols, ...)
        if len(positional) < 4:
            return []
        target_table = _py_string_text(positional[1], source)
        local_cols_node, remote_cols_node = positional[2], positional[3]
        if not target_table or local_cols_node.type != "list" or remote_cols_node.type != "list":
            return []
        local_cols = [_py_string_text(c, source) for c in local_cols_node.named_children]
        remote_cols = [_py_string_text(c, source) for c in remote_cols_node.named_children]
        ondelete_node = _py_kwarg(args, "ondelete", source)
        on_delete = _py_string_text(ondelete_node, source) if ondelete_node else None
        events = []
        for local_col, remote_col in zip(local_cols, remote_cols):
            if not local_col or not remote_col:
                continue
            events.append(
                {"kind": "add_relation", "table": table, "file": rel_path, "line": line,
                 "relation": {"from_column": local_col, "to_table": target_table,
                              "to_column": remote_col,
                              "on_delete": on_delete.upper() if on_delete else None,
                              "file": rel_path, "line": line}}
            )
        return events

    if method == "execute":
        if not positional:
            return []
        text = _py_string_text(positional[0], source)
        if text is None:
            return [{"kind": "unsupported", "file": rel_path, "line": line,
                     "statement": f"batch_op.execute with an unresolved sql argument: {_py_text(positional[0], source)}"}]
        if not text:
            return []
        return [{"kind": "raw_sql", "sql": text, "file": rel_path, "line": line}]

    return []


def _alembic_upgrade_events(upgrade_body: Node, source: bytes, rel_path: str) -> list[dict]:
    events: list[dict] = []
    batch_scopes = _collect_batch_alter_table_scopes(upgrade_body, source)

    for call in _py_walk_calls(upgrade_body):
        receiver = _py_call_receiver(call, source)
        op_name = _py_call_name(call, source)
        line = call.start_point[0] + 1
        args = _py_args(call)
        positional = _py_positional(args)

        if receiver == "op" and op_name in _ALEMBIC_NON_OPERATIONS:
            continue

        if receiver == "op" and op_name == "batch_alter_table":
            # The with-header itself; _collect_batch_alter_table_scopes
            # already captured what it needs from this call.
            continue

        batch_table = batch_scopes.get((call.start_byte, call.end_byte))
        if batch_table is not None:
            if op_name is None:
                continue
            if op_name in _ALEMBIC_BATCH_UNSUPPORTED_METHODS:
                events.append(
                    {"kind": "unsupported", "file": rel_path, "line": line,
                     "statement": f"batch_op.{op_name}(...) not modeled"}
                )
                continue
            if op_name not in _ALEMBIC_BATCH_METHODS:
                # Genuinely unrecognized batch_op method (e.g.
                # batch_op.add_constraint) - flag it rather than falling
                # through to _alembic_batch_op_events' own `return []`
                # fallback, which is reserved for a RECOGNIZED method
                # whose specific arguments didn't parse (same silent
                # convention every other op dispatch in this module uses
                # for that narrower case).
                events.append(
                    {"kind": "unsupported", "file": rel_path, "line": line,
                     "statement": f"batch_op.{op_name}(...) not modeled"}
                )
                continue
            batch_events = _alembic_batch_op_events(
                op_name, batch_table, positional, args, source, rel_path, line
            )
            events.extend(batch_events)
            continue

        if receiver != "op":
            continue

        if op_name == "create_table":
            if not positional:
                continue
            table = _py_string_text(positional[0], source)
            if table is None:
                events.append(
                    {"kind": "unsupported", "file": rel_path, "line": line,
                     "statement": f"op.create_table with an unresolved name: {_py_text(positional[0], source)}"}
                )
                continue
            columns: list[dict] = []
            relations: list[dict] = []
            for member in positional[1:]:
                if member.type != "call":
                    continue
                member_name = _py_call_name(member, source)
                if member_name == "Column":
                    column, relation = _alembic_column_from_call(member, source, rel_path, line)
                    if column is not None:
                        columns.append(column)
                    if relation is not None:
                        relations.append({**relation, "from_column": relation["from_column"]})
                elif member_name == "ForeignKeyConstraint":
                    fk_args = _py_positional(_py_args(member))
                    if len(fk_args) >= 2 and fk_args[0].type == "list" and fk_args[1].type == "list":
                        local_cols = [
                            _py_string_text(c, source) for c in fk_args[0].named_children
                        ]
                        remote_cols = [
                            _py_string_text(c, source) for c in fk_args[1].named_children
                        ]
                        for local_col, remote in zip(local_cols, remote_cols):
                            if not local_col or not remote or "." not in remote:
                                continue
                            to_table, to_column = remote.rsplit(".", 1)
                            relations.append(
                                {"from_column": local_col, "to_table": to_table,
                                 "to_column": to_column, "on_delete": None,
                                 "file": rel_path, "line": line}
                            )
            # Unlike Django's AutoField or Rails' create_table default,
            # Alembic/SQLAlchemy never synthesizes an id column - a table
            # created without an explicit primary key genuinely has none.
            events.append(
                {"kind": "create_table", "table": table, "file": rel_path, "line": line,
                 "columns": columns, "relations": relations}
            )
            continue

        if op_name == "add_column":
            if len(positional) < 2 or positional[1].type != "call":
                continue
            table = _py_string_text(positional[0], source)
            column, relation = _alembic_column_from_call(positional[1], source, rel_path, line)
            if table is None or column is None:
                continue
            events.append(
                {"kind": "add_column", "table": table, "file": rel_path, "line": line,
                 "column": column, "relation": relation}
            )
            continue

        if op_name == "create_index":
            if len(positional) < 2:
                continue
            index_name = _py_string_text(_py_unwrap_op_f(positional[0], source), source)
            table = _py_string_text(positional[1], source)
            cols_node = positional[2] if len(positional) > 2 else None
            columns = []
            if cols_node is not None and cols_node.type == "list":
                columns = [c for c in (_py_string_text(n, source) for n in cols_node.named_children) if c]
            unique = _py_bool_kwarg(args, "unique", source)
            if index_name and table:
                events.append(
                    {"kind": "create_index", "table": table, "name": index_name,
                     "columns": columns, "unique": unique, "file": rel_path, "line": line}
                )
            continue

        if op_name == "create_foreign_key":
            if len(positional) < 5:
                continue
            source_table = _py_string_text(positional[1], source)
            target_table = _py_string_text(positional[2], source)
            local_cols_node, remote_cols_node = positional[3], positional[4]
            if (
                source_table and target_table
                and local_cols_node.type == "list" and remote_cols_node.type == "list"
            ):
                local_cols = [_py_string_text(c, source) for c in local_cols_node.named_children]
                remote_cols = [_py_string_text(c, source) for c in remote_cols_node.named_children]
                ondelete_node = _py_kwarg(args, "ondelete", source)
                on_delete = _py_string_text(ondelete_node, source) if ondelete_node else None
                for local_col, remote_col in zip(local_cols, remote_cols):
                    if not local_col or not remote_col:
                        continue
                    events.append(
                        {"kind": "add_relation", "table": source_table, "file": rel_path, "line": line,
                         "relation": {"from_column": local_col, "to_table": target_table,
                                      "to_column": remote_col,
                                      "on_delete": on_delete.upper() if on_delete else None,
                                      "file": rel_path, "line": line}}
                    )
            continue

        if op_name == "drop_table":
            if not positional:
                continue
            table = _py_string_text(positional[0], source)
            if table:
                events.append(
                    {"kind": "remove_table", "table": table, "file": rel_path, "line": line}
                )
            continue

        if op_name == "drop_column":
            if len(positional) < 2:
                continue
            table = _py_string_text(positional[0], source)
            col_name = _py_string_text(positional[1], source)
            if table and col_name:
                events.append(
                    {"kind": "remove_column", "table": table, "name": col_name,
                     "file": rel_path, "line": line}
                )
            continue

        if op_name == "alter_column":
            if len(positional) < 2:
                continue
            table = _py_string_text(positional[0], source)
            col_name = _py_string_text(positional[1], source)
            if not table or not col_name:
                continue
            # See the matching comment in _alembic_batch_op_events - a
            # pure rename via new_column_name (no type_/nullable/
            # server_default alongside it) previously produced no event
            # at all, and a rename combined with another change silently
            # kept the column under its old name.
            new_name_kw = _py_kwarg(args, "new_column_name", source)
            new_name = _py_string_text(new_name_kw, source) if new_name_kw is not None else None
            if new_name:
                events.append(
                    {"kind": "rename_column", "table": table, "old_name": col_name,
                     "new_name": new_name, "file": rel_path, "line": line}
                )
                col_name = new_name
            changes: dict = {}
            type_kw = _py_kwarg(args, "type_", source)
            if type_kw is not None and type_kw.type == "call":
                changes["type"] = (_py_call_name(type_kw, source) or "UNKNOWN").upper()
            nullable_kw = _py_kwarg(args, "nullable", source)
            if nullable_kw is not None:
                changes["nullable"] = nullable_kw.type == "true"
            default_kw = _py_kwarg(args, "server_default", source)
            if default_kw is not None:
                changes["default"] = _py_scalar_default(default_kw, source)
            if changes:
                events.append(
                    {"kind": "alter_column", "table": table, "name": col_name,
                     "changes": changes, "file": rel_path, "line": line}
                )
            continue

        if op_name == "drop_index":
            if not positional:
                continue
            index_name = _py_string_text(_py_unwrap_op_f(positional[0], source), source)
            table_kw = _py_kwarg(args, "table_name", source)
            table = _py_string_text(table_kw, source) if table_kw else (
                _py_string_text(positional[1], source) if len(positional) > 1 else None
            )
            if index_name and table:
                events.append(
                    {"kind": "remove_index", "table": table, "name": index_name,
                     "file": rel_path, "line": line}
                )
            continue

        if op_name == "rename_table":
            if len(positional) < 2:
                continue
            old_table = _py_string_text(positional[0], source)
            new_table = _py_string_text(positional[1], source)
            if old_table and new_table:
                events.append(
                    {"kind": "rename_table", "old_table": old_table, "new_table": new_table,
                     "file": rel_path, "line": line}
                )
            continue

        if op_name == "execute":
            if not positional:
                continue
            text = _py_string_text(positional[0], source)
            if text:
                events.append({"kind": "raw_sql", "sql": text, "file": rel_path, "line": line})
            else:
                # Real gap found via audit (same shape as Django's RunSQL
                # and Rails' execute, both fixed alongside this): op.execute
                # is one of the three explicitly "modeled" raw-SQL escape
                # hatches this module's own docstring names - a non-literal
                # argument (a variable, an f-string, a function call) must
                # not make the whole call vanish with nothing recorded.
                events.append(
                    {"kind": "unsupported", "file": rel_path, "line": line,
                     "statement": f"op.execute(...) with an unresolved argument: {_py_text(positional[0], source)}"}
                )
            continue

        if op_name is None:
            continue

        # Anything reaching here wasn't handled by any modeled branch above
        # (each ends in `continue`) - flag it rather than silently dropping
        # it, same reasoning as Django's catch-all above.
        events.append(
            {"kind": "unsupported", "file": rel_path, "line": line,
             "statement": f"op.{op_name}(...) not modeled"}
        )

    return events


def alembic_events_from_source(source: bytes, rel_path: str) -> list[dict]:
    """One Alembic migration file's real DDL events, from its raw source
    bytes - the single-file primitive extract_alembic_migrations' directory
    scan is built on, also used directly by Flash Review (see
    scan_worker/flash_review.py's schema/endpoint context). Only
    statements inside def upgrade(): are read, matching
    extract_alembic_migrations' own scope."""
    parser = _py_parser()
    tree = parser.parse(source)
    events: list[dict] = []
    stack = list(reversed(tree.root_node.children))
    while stack:
        node = stack.pop()
        if node.type == "function_definition":
            name_node = node.child_by_field_name("name")
            if name_node is not None and _py_text(name_node, source) == "upgrade":
                body = node.child_by_field_name("body")
                if body is not None:
                    events.extend(_alembic_upgrade_events(body, source, rel_path))
            continue
        stack.extend(reversed(node.children))
    return events


_ALEMBIC_HEADER = re.compile(rb"^(revision|down_revision|depends_on)\b[^=\n]*=\s*(\([^)]*\)|\[[^\]]*\]|.*)", re.M)


def alembic_order(sources: dict[str, bytes]) -> list[str]:
    """The migration files in the order Alembic runs them: each after the revisions it names. Files that nothing orders,
    such as those of two branches, stay in path order."""
    names: dict[bytes, str] = {}
    needs: dict[str, list[bytes]] = {}
    for path in sorted(sources):
        needs[path] = []
        for key, value in _ALEMBIC_HEADER.findall(sources[path]):
            found = re.findall(rb"""["']([^"']+)["']""", re.sub(rb"#.*", b"", value))
            if key != b"revision":
                needs[path] += found
            elif found:
                names.setdefault(found[0], path)
    order: dict[str, None] = {}
    started: set[str] = set()
    for first in needs:
        stack = [first]
        while stack:
            path = stack[-1]
            waiting = [] if path in started else [names[r] for r in needs[path] if r in names and names[r] not in started]
            started.add(path)
            if waiting:
                stack += reversed(waiting)
            else:
                order.setdefault(stack.pop())
    return list(order)


def extract_alembic_migrations(
    repo_path: Path, migration_directories: list[str]
) -> tuple[list[dict], list[str]]:
    found: dict[str, bytes] = {}
    for directory in migration_directories:
        # Alembic's own generator names the migrations directory "alembic"
        # by default, but real projects commonly rename it - Apache
        # Superset (a large, well-known real repo) uses migrations/
        # versions, not alembic/versions; matching only the literal
        # default missed it entirely, confirmed directly. "versions" is
        # genuinely Alembic's fixed subdirectory name regardless of what
        # its parent is called, so any directory literally named
        # "versions" is a candidate here - each file is still content-
        # verified below (a real `down_revision =` assignment) before
        # being treated as Alembic, since "versions" alone is a more
        # generic name than this module's other directory checks.
        if Path(directory).name != "versions":
            continue
        base = repo_path / directory
        if not base.is_dir():
            continue
        files = sorted(
            (f for f in base.glob("*.py") if f.is_file() and not f.is_symlink()),
            key=lambda p: p.relative_to(repo_path).as_posix(),
        )
        for path in files:
            rel_path = path.relative_to(repo_path).as_posix()
            source = read_bytes_or_none(path)
            if source is None:
                continue
            if b"down_revision" in source:
                found[path.relative_to(repo_path).as_posix()] = source
    sources = alembic_order(found)
    return [event for path in sources for event in alembic_events_from_source(found[path], path)], sources


# ---------------------------------------------------------------------------
# Rails
# ---------------------------------------------------------------------------


def _rb_text(node: Node, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode(errors="replace")


_RB_ESCAPES = {'\\"': '"', "\\'": "'", "\\\\": "\\", "\\n": "\n", "\\t": "\t"}


def _rb_symbol_text(node: Node, source: bytes) -> str | None:
    if node.type == "simple_symbol":
        return _rb_text(node, source).lstrip(":")
    if node.type == "string":
        if any(c.type == "interpolation" for c in node.children):
            return None
        parts = []
        for child in node.children:
            text = source[child.start_byte : child.end_byte].decode(errors="replace")
            if child.type == "string_content":
                parts.append(text)
            elif child.type == "escape_sequence":
                # Only the plain ones are decoded; guessing at any other would change the name being read.
                if text not in _RB_ESCAPES:
                    return None
                parts.append(_RB_ESCAPES[text])
        return "".join(parts)
    return None


def _rb_symbol_list(node: Node, source: bytes) -> list[str]:
    """The names in `:a`, `"a"` or `[:a, "b"]`."""
    nodes = node.named_children if node.type == "array" else [node]
    return [name for n in nodes if (name := _rb_symbol_text(n, source))]


def _rb_call_name(call: Node, source: bytes) -> str | None:
    method = call.child_by_field_name("method")
    return _rb_text(method, source) if method is not None else None


def _rb_call_receiver(call: Node, source: bytes) -> str | None:
    receiver = call.child_by_field_name("receiver")
    return _rb_text(receiver, source) if receiver is not None else None


def _rails_reversible_dir_names(root: Node, source: bytes) -> set[str]:
    """Every block-parameter name bound by a `reversible do |dir| ... end`
    call anywhere in this file - almost always just `{"dir"}`, but read
    from the real source rather than hardcoded, since the parameter name
    is the migration author's choice, not a Rails-enforced convention.
    """
    names: set[str] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "call" and _rb_call_name(node, source) == "reversible":
            do_block = node.child_by_field_name("block") or next(
                (c for c in node.children if c.type == "do_block"), None
            )
            if do_block is not None:
                params = next(
                    (c for c in do_block.children if c.type == "block_parameters"), None
                )
                if params is not None:
                    names.update(
                        _rb_text(c, source) for c in params.children if c.type == "identifier"
                    )
        stack.extend(node.children)
    return names


def _rb_args(call: Node) -> list[Node]:
    args = call.child_by_field_name("arguments")
    if args is None:
        return []
    return list(args.named_children)


def _rb_kwarg(args: list[Node], name: str, source: bytes) -> Node | None:
    for arg in args:
        if arg.type != "pair":
            continue
        key = arg.child_by_field_name("key")
        if key is None:
            continue
        key_text = _rb_text(key, source).lstrip(":")
        if key_text == name:
            return arg.child_by_field_name("value")
    return None


def _rb_bool_kwarg(args: list[Node], name: str, source: bytes) -> bool | None:
    value = _rb_kwarg(args, name, source)
    if value is None:
        return None
    return value.type == "true"


_IRREGULAR_SUFFIXES = (("y", "ies"), ("s", "ses"), ("x", "xes"), ("ch", "ches"), ("sh", "shes"))


def _pluralize(word: str) -> str:
    """A regular-noun heuristic, not a real inflector - see module docstring."""
    lower = word.lower()
    if lower.endswith(("ay", "ey", "iy", "oy", "uy")):
        return lower + "s"
    for suffix, replacement in _IRREGULAR_SUFFIXES:
        if lower.endswith(suffix) and suffix != "s":
            return lower[: -len(suffix)] + replacement
    if lower.endswith("s"):
        return lower
    return lower + "s"


# Plural ending -> singular ending. Several can fit one word ("movies" is not
# "movy"), so callers try each against the columns that exist.
_SINGULAR_ENDINGS = (
    ("people", "person"), ("children", "child"), ("men", "man"), ("ies", "y"), ("ies", "ie"),
    ("ses", "sis"), ("ves", "f"), ("ves", "fe"), ("zzes", "z"), ("ices", "ex"), ("ices", "ix"),
    ("a", "um"), ("s", ""), ("es", ""), ("", ""),
)


def _rails_singulars(word: str) -> list[str]:
    """Every singular `word` could have, likeliest first."""
    return [word.removesuffix(p) + s for p, s in _SINGULAR_ENDINGS if word.endswith(p)]


def _rails_index_name(table: str, columns: list[str]) -> str:
    """The name Rails gives an index that was not given one."""
    return f"index_{table}_on_{'_and_'.join(columns)}"


def _rails_reference_foreign_key_target_table(args: list[Node], source: bytes, ref_name: str) -> str | None:
    """The real target table for a `references`/`belongs_to`/`add_reference`/
    `add_belongs_to` column's foreign key, or None if no FK is declared at
    all - `foreign_key:` bare `true` means "on, target the pluralized
    reference name" (Rails' own default), but `foreign_key: { to_table:
    :users }` (needed whenever the reference name itself doesn't match its
    real target table, e.g. `approved_by`/`assigned_to`/`reviewer` all
    pointing at `users`) was treated identically to `foreign_key: false` -
    `_rb_bool_kwarg`'s `value.type == "true"` check is false for a hash
    node just as much as for the literal `false`, silently dropping a
    real, explicit FK relationship rather than just getting its target
    table wrong. Real, common enough to matter: any "who did this" style
    reference (approver, assignee, reviewer, last-modified-by) needs
    exactly this override, since none of those names pluralize to their
    real target table.
    """
    value = _rb_kwarg(args, "foreign_key", source)
    if value is None or value.type == "false":
        return None
    if value.type == "true":
        return _pluralize(ref_name)
    if value.type == "hash":
        hash_pairs = [c for c in value.named_children if c.type == "pair"]
        to_table_node = _rb_kwarg(hash_pairs, "to_table", source)
        if to_table_node is not None:
            explicit = _rb_symbol_text(to_table_node, source)
            return explicit or None
        return _pluralize(ref_name)
    return None


def _rails_unresolved_fk_to_table(args: list[Node], source: bytes) -> Node | None:
    value = _rb_kwarg(args, "foreign_key", source)
    if value is not None and value.type == "hash":
        hash_pairs = [c for c in value.named_children if c.type == "pair"]
        to_table_node = _rb_kwarg(hash_pairs, "to_table", source)
        if to_table_node is not None and not _rb_symbol_text(to_table_node, source):
            return to_table_node
    return None


def _rails_column_from_typed_call(
    call: Node, source: bytes, rel_path: str, line: int, *, any_type: bool = False
) -> tuple[dict | None, dict | None]:
    """`any_type` is for db/schema.rb, where Rails writes one `t.<type>` per
    column and nothing else, so a type this module has never heard of is
    still a column."""
    method = _rb_call_name(call, source)
    args = _rb_args(call)
    positional = [a for a in args if a.type != "pair"]

    if method in ("references", "belongs_to"):
        if not positional:
            return None, None
        ref_name = _rb_symbol_text(positional[0], source)
        if not ref_name:
            return None, None
        column = {
            "name": f"{ref_name}_id", "type": "BIGINT", "primary_key": False,
            "nullable": _rb_bool_kwarg(args, "null", source) is not False,
            "unique": False, "default": None, "file": rel_path, "line": line,
        }
        relation = None
        # Rails' own default for foreign_key: on a reference/belongs_to
        # column is false - unlike `null:` (nullable by default), a real
        # FK constraint is opt-in, only added when foreign_key: true (or
        # an options hash, e.g. `foreign_key: { to_table: :users }`) is
        # explicit. Treating a missing kwarg as "assume true" (this
        # module's behavior until an earlier fix) fabricated a constraint
        # that does not exist in the real schema for the common,
        # undecorated `t.references :author` / `add_reference :posts,
        # :author` shape.
        target_table = _rails_reference_foreign_key_target_table(args, source, ref_name)
        if target_table is not None:
            relation = {
                "from_column": column["name"], "to_table": target_table,
                "to_column": "id", "on_delete": None, "file": rel_path, "line": line,
            }
        return column, relation

    if method not in _RAILS_TYPE_METHODS and not any_type:
        return None, None
    if not positional:
        return None, None
    col_name = _rb_symbol_text(positional[0], source)
    if not col_name:
        return None, None
    null_kw = _rb_bool_kwarg(args, "null", source)
    default_node = _rb_kwarg(args, "default", source)
    if method == "virtual":
        # A generated column: its real type is the `type:` option.
        type_node = _rb_kwarg(args, "type", source)
        method = (_rb_symbol_text(type_node, source) if type_node is not None else None) or method
    column = {
        "name": col_name, "type": method.upper(), "primary_key": False,
        "nullable": null_kw is not False,
        "unique": _rb_bool_kwarg(args, "unique", source) is True,
        "default": _rb_text(default_node, source) if default_node is not None else None,
        "file": rel_path, "line": line,
    }
    return column, None


def _rails_foreign_key_events(
    table: str, to_table: str, args: list[Node], source: bytes, rel_path: str, line: int,
    own_columns: set[str] | None = None,
) -> list[dict]:
    """The relation events of one foreign key, one per column pair.

    `own_columns` is given for db/schema.rb, which lists every column: a
    column Rails left out is then looked up there instead of guessed.
    """
    def unread(reason: str) -> list[dict]:
        return [{"kind": "unsupported", "file": rel_path, "line": line,
                 "statement": f"foreign key from {table} to {to_table}: {reason}"}]

    column_kw = _rb_kwarg(args, "column", source)
    key_kw = _rb_kwarg(args, "primary_key", source)
    if column_kw is not None:
        columns = _rb_symbol_list(column_kw, source)
    elif own_columns is None:
        columns = [f"{to_table[:-1]}_id"]
    else:
        columns = [c for name in _rails_singulars(to_table) if (c := f"{name}_id") in own_columns][:1]
        if not columns:
            return unread("its column could not be worked out")
    keys = _rb_symbol_list(key_kw, source) if key_kw is not None else ["id"]
    if not columns or len(columns) != len(keys):
        if column_kw is not None and not columns and column_kw.type == "string":
            return unread(f"its column could not be read: {_rb_text(column_kw, source)}")
        return unread("its columns could not be read")
    on_delete_kw = _rb_kwarg(args, "on_delete", source)
    on_delete = _rb_symbol_text(on_delete_kw, source) if on_delete_kw is not None else None
    name_kw = _rb_kwarg(args, "name", source)
    name = _rb_symbol_text(name_kw, source) if name_kw is not None else None
    return [
        {"kind": "add_relation", "table": table, "file": rel_path, "line": line,
         "relation": {"from_column": column, "to_table": to_table, "to_column": key,
                      "on_delete": on_delete.upper() if on_delete else None,
                      "file": rel_path, "line": line, **({"name": name} if name else {})}}
        for column, key in zip(columns, keys)
    ]


def _rails_block_side_events(
    method: str, args: list[Node], positional: list[Node],
    table: str, source: bytes, rel_path: str, line: int
) -> list[dict]:
    """`t.index`/`t.foreign_key` inside a `create_table do |t|` or
    `change_table do |t|` block - the same two calls, accepted identically
    by both block forms. Returns nothing for anything else; each caller
    already special-cases its own remaining `t.<method>` shapes
    (timestamps, typed columns, and - change_table only - remove/rename).

    Both were previously silently dropped: neither is a type method
    (`_RAILS_TYPE_METHODS`) nor `references`/`belongs_to`, so
    `_rails_column_from_typed_call` returned `(None, None)` for them with
    no `unsupported` fallback - a real, common Rails idiom
    (`create_table :posts do |t| ... t.index :title; t.foreign_key
    :authors ... end`) vanished from the schema with zero trace, the
    exact failure mode this module's own docstring says it exists to
    prevent.
    """
    if method == "index":
        columns = _rb_symbol_list(positional[0], source) if positional else []
        if not columns:
            return []
        name_kw = _rb_kwarg(args, "name", source)
        name = _rb_symbol_text(name_kw, source) if name_kw is not None else None
        return [{
            "kind": "create_index", "table": table,
            "name": name or _rails_index_name(table, columns), "columns": columns,
            "unique": _rb_bool_kwarg(args, "unique", source) is True,
            "file": rel_path, "line": line,
        }]
    if method == "foreign_key":
        to_table = _rb_symbol_text(positional[0], source) if positional else None
        if not to_table:
            return []
        return _rails_foreign_key_events(table, to_table, args, source, rel_path, line)
    return []


def _rails_id_type(args: list[Node], source: bytes) -> str:
    """The primary key's type: `id: :uuid`, `id: { type: :string }`, or
    Rails' own default."""
    value = _rb_kwarg(args, "id", source)
    if value is not None and value.type == "hash":
        value = _rb_kwarg(list(value.named_children), "type", source)
    name = _rb_symbol_text(value, source) if value is not None else None
    return name.upper() if name else "BIGINT"


def _rails_create_table_events(
    call: Node, source: bytes, rel_path: str, *, schema_file: bool = False
) -> list[dict]:
    args = _rb_args(call)
    positional = [a for a in args if a.type != "pair"]
    if not positional:
        return []
    table = _rb_symbol_text(positional[0], source)
    if not table:
        return []
    line = call.start_point[0] + 1
    id_kw = _rb_kwarg(args, "id", source)
    pk_kw = _rb_kwarg(args, "primary_key", source)
    pk_names = _rb_symbol_list(pk_kw, source) if pk_kw is not None else []
    # `primary_key: ["a", "b"]` names columns declared in the block, so there
    # is no column of its own to add. `id: :uuid` is an id with another type.
    composite = pk_kw is not None and pk_kw.type == "array"
    id_disabled = composite or (id_kw is not None and id_kw.type in ("false", "nil"))

    columns: list[dict] = []
    relations: list[dict] = []
    if not id_disabled:
        columns.append(
            {"name": pk_names[0] if pk_names else "id", "type": _rails_id_type(args, source),
             "primary_key": True, "nullable": False,
             "unique": True, "default": None, "file": rel_path, "line": line}
        )

    checks: list[dict] = []
    unique_columns: set[str] = set()
    extra_events: list[dict] = []
    do_block = call.child_by_field_name("block") or next(
        (c for c in call.children if c.type == "do_block"), None
    )
    if do_block is not None:
        body = do_block.child_by_field_name("body")
        inner_calls = body.named_children if body is not None else []
        for inner in inner_calls:
            if inner.type != "call" or _rb_call_name(inner, source) == "":
                continue
            method = _rb_call_name(inner, source)
            inner_line = inner.start_point[0] + 1
            if method == "timestamps":
                for tcol in ("created_at", "updated_at"):
                    columns.append(
                        {"name": tcol, "type": "DATETIME", "primary_key": False,
                         "nullable": False, "unique": False, "default": None,
                         "file": rel_path, "line": inner_line}
                    )
                continue
            inner_args = _rb_args(inner)
            inner_positional = [a for a in inner_args if a.type != "pair"]
            side_events = _rails_block_side_events(
                method, inner_args, inner_positional, table, source, rel_path, inner_line
            )
            if side_events:
                extra_events.extend(side_events)
                continue
            if method == "check_constraint":
                expression = _rb_symbol_text(inner_positional[0], source) if inner_positional else None
                name_kw = _rb_kwarg(inner_args, "name", source)
                if expression:
                    checks.append(
                        {"name": _rb_symbol_text(name_kw, source) if name_kw is not None else None,
                         "column": None, "expression": expression, "file": rel_path, "line": inner_line}
                    )
                continue
            if method in ("exclusion_constraint", "unique_constraint") and inner_positional:
                names = _rb_symbol_list(inner_positional[0], source)
                if method == "unique_constraint" and len(names) == 1:
                    unique_columns.add(names[0])
                else:
                    extra_events.append(
                        {"kind": "unsupported", "file": rel_path, "line": inner_line,
                         "statement": f"{method} on {table} not modeled: "
                                      f"{_rb_text(inner_positional[0], source)}"}
                    )
                continue
            if method in ("index", "foreign_key"):
                continue
            column, relation = _rails_column_from_typed_call(
                inner, source, rel_path, inner_line, any_type=schema_file
            )
            if column is not None:
                if composite and column["name"] in pk_names:
                    column["primary_key"] = True
                    column["nullable"] = False
                columns.append(column)
            if relation is not None:
                relations.append(relation)
            if _rb_call_name(inner, source) in ("references", "belongs_to"):
                bad_to_table = _rails_unresolved_fk_to_table(inner_args, source)
                if bad_to_table is not None:
                    extra_events.append(
                        {"kind": "unsupported", "file": rel_path, "line": inner_line,
                         "statement": f"{method} with an unresolved to_table: {_rb_text(bad_to_table, source)}"}
                    )
    for column in columns:
        if column["name"] in unique_columns:
            column["unique"] = True

    return [
        {"kind": "create_table", "table": table, "file": rel_path, "line": line,
         "columns": columns, "relations": relations, "checks": checks}
    ] + extra_events


_RAILS_REMOVE_MANY = {"remove_columns", "remove_reference", "remove_references", "remove_belongs_to", "remove_timestamps"}


def _rails_remove_many(method: str, table: str, names: list[Node], source: bytes, rel_path: str, line: int) -> list[dict]:
    """The columns that `remove_columns`, `remove_reference` and `remove_timestamps` drop."""
    if method == "remove_timestamps":
        columns = ["created_at", "updated_at"]
    else:
        ending = "" if method == "remove_columns" else "_id"
        columns = [f"{text}{ending}" for text in (_rb_symbol_text(n, source) for n in names) if text]
    return [{"kind": "remove_column", "table": table, "name": name, "file": rel_path, "line": line} for name in columns]


def _rails_change_table_events(call: Node, source: bytes, rel_path: str) -> list[dict]:
    """`change_table :table do |t| ... end` - the same `t.<type>`/
    `t.references`/`t.timestamps` calls create_table's block accepts, plus
    `t.remove`/`t.rename`, applied to an existing table rather than a new
    one."""
    args = _rb_args(call)
    positional = [a for a in args if a.type != "pair"]
    if not positional:
        return []
    table = _rb_symbol_text(positional[0], source)
    if not table:
        return []

    events: list[dict] = []
    do_block = call.child_by_field_name("block") or next(
        (c for c in call.children if c.type == "do_block"), None
    )
    if do_block is None:
        return []
    body = do_block.child_by_field_name("body")
    inner_calls = body.named_children if body is not None else []
    for inner in inner_calls:
        if inner.type != "call":
            continue
        method = _rb_call_name(inner, source)
        inner_line = inner.start_point[0] + 1
        inner_args = _rb_args(inner)
        inner_positional = [a for a in inner_args if a.type != "pair"]

        if method in ("references", "belongs_to"):
            bad_to_table = _rails_unresolved_fk_to_table(inner_args, source)
            if bad_to_table is not None:
                events.append(
                    {"kind": "unsupported", "file": rel_path, "line": inner_line,
                     "statement": f"{method} with an unresolved to_table: {_rb_text(bad_to_table, source)}"}
                )
        if method == "remove":
            for target in inner_positional:
                col_name = _rb_symbol_text(target, source)
                if col_name:
                    events.append(
                        {"kind": "remove_column", "table": table, "name": col_name,
                         "file": rel_path, "line": inner_line}
                    )
            continue
        if method in _RAILS_REMOVE_MANY:
            events.extend(_rails_remove_many(method, table, inner_positional, source, rel_path, inner_line))
            continue
        if method == "rename":
            if len(inner_positional) >= 2:
                old_name = _rb_symbol_text(inner_positional[0], source)
                new_name = _rb_symbol_text(inner_positional[1], source)
                if old_name and new_name:
                    events.append(
                        {"kind": "rename_column", "table": table, "old_name": old_name,
                         "new_name": new_name, "file": rel_path, "line": inner_line}
                    )
            continue
        if method in ("index", "foreign_key"):
            events.extend(_rails_block_side_events(
                method, inner_args, inner_positional, table, source, rel_path, inner_line
            ))
            continue
        if method == "timestamps":
            for tcol in ("created_at", "updated_at"):
                events.append(
                    {"kind": "add_column", "table": table, "file": rel_path, "line": inner_line,
                     "column": {"name": tcol, "type": "DATETIME", "primary_key": False,
                                "nullable": False, "unique": False, "default": None,
                                "file": rel_path, "line": inner_line},
                     "relation": None}
                )
            continue
        column, relation = _rails_column_from_typed_call(inner, source, rel_path, inner_line)
        if column is not None:
            events.append(
                {"kind": "add_column", "table": table, "file": rel_path, "line": inner_line,
                 "column": column, "relation": relation}
            )

    return events


def _rails_top_level_events(call: Node, source: bytes, rel_path: str) -> list[dict]:
    method = _rb_call_name(call, source)
    line = call.start_point[0] + 1
    args = _rb_args(call)
    positional = [a for a in args if a.type != "pair"]

    if method == "add_column":
        if len(positional) < 3:
            return []
        table = _rb_symbol_text(positional[0], source)
        col_name = _rb_symbol_text(positional[1], source)
        col_type = _rb_symbol_text(positional[2], source)
        if not table or not col_name or not col_type:
            return []
        null_kw = _rb_bool_kwarg(args, "null", source)
        default_node = _rb_kwarg(args, "default", source)
        column = {
            "name": col_name, "type": col_type.upper(), "primary_key": False,
            "nullable": null_kw is not False,
            "unique": _rb_bool_kwarg(args, "unique", source) is True,
            "default": _rb_text(default_node, source) if default_node is not None else None,
            "file": rel_path, "line": line,
        }
        return [{"kind": "add_column", "table": table, "file": rel_path, "line": line,
                 "column": column, "relation": None}]

    if method == "add_index":
        if len(positional) < 2:
            return []
        table = _rb_symbol_text(positional[0], source)
        cols_node = positional[1]
        if cols_node.type == "array":
            columns = [c for c in (_rb_symbol_text(n, source) for n in cols_node.named_children) if c]
        else:
            single = _rb_symbol_text(cols_node, source)
            columns = [single] if single else []
        if not table or not columns:
            return []
        name_kw = _rb_kwarg(args, "name", source)
        index_name = _rb_symbol_text(name_kw, source) if name_kw else None
        if not index_name:
            # Explicit name: given but not a statically-resolvable string/symbol
            # literal (e.g. a constant reference) - fall back to Rails' own
            # auto-generated name rather than emitting a nameless index.
            index_name = _rails_index_name(table, columns)
        return [{"kind": "create_index", "table": table, "name": index_name,
                 "columns": columns, "unique": _rb_bool_kwarg(args, "unique", source) is True,
                 "file": rel_path, "line": line}]

    if method in ("add_reference", "add_belongs_to"):
        if len(positional) < 2:
            return []
        table = _rb_symbol_text(positional[0], source)
        ref_name = _rb_symbol_text(positional[1], source)
        if not table or not ref_name:
            return []
        column = {
            "name": f"{ref_name}_id", "type": "BIGINT", "primary_key": False,
            "nullable": _rb_bool_kwarg(args, "null", source) is not False,
            "unique": False, "default": None, "file": rel_path, "line": line,
        }
        events = [{"kind": "add_column", "table": table, "file": rel_path, "line": line,
                   "column": column, "relation": None}]
        target_table = _rails_reference_foreign_key_target_table(args, source, ref_name)
        if target_table is not None:
            events.append(
                {"kind": "add_relation", "table": table, "file": rel_path, "line": line,
                 "relation": {"from_column": column["name"], "to_table": target_table,
                              "to_column": "id", "on_delete": None,
                              "file": rel_path, "line": line}}
            )
        else:
            bad_to_table = _rails_unresolved_fk_to_table(args, source)
            if bad_to_table is not None:
                events.append(
                    {"kind": "unsupported", "file": rel_path, "line": line,
                     "statement": f"{method} with an unresolved to_table: {_rb_text(bad_to_table, source)}"}
                )
        return events

    if method == "add_foreign_key":
        if len(positional) < 2:
            return []
        from_table = _rb_symbol_text(positional[0], source)
        to_table = _rb_symbol_text(positional[1], source)
        if not from_table or not to_table:
            return []
        return _rails_foreign_key_events(from_table, to_table, args, source, rel_path, line)

    if method == "add_check_constraint":
        table = _rb_symbol_text(positional[0], source) if len(positional) > 1 else None
        if not table:
            return []
        expression = _rb_symbol_text(positional[1], source)
        if not expression:
            return [{"kind": "unsupported", "file": rel_path, "line": line,
                     "statement": f"check constraint on {table}: its condition could not be read"}]
        name_kw = _rb_kwarg(args, "name", source)
        return [{"kind": "add_check", "table": table, "file": rel_path, "line": line,
                 "check": {"name": _rb_symbol_text(name_kw, source) if name_kw is not None else None,
                           "column": None, "expression": expression, "file": rel_path, "line": line}}]

    if method == "remove_check_constraint":
        table = _rb_symbol_text(positional[0], source) if positional else None
        name_kw = _rb_kwarg(args, "name", source)
        name = _rb_symbol_text(name_kw, source) if name_kw is not None else None
        expression = _rb_symbol_text(positional[1], source) if len(positional) > 1 else None
        if not table or not (name or expression):
            return [{"kind": "unsupported", "file": rel_path, "line": line,
                     "statement": f"remove_check_constraint: which check could not be read"}]
        return [{"kind": "remove_check", "table": table, "name": name, "expression": expression,
                 "file": rel_path, "line": line}]

    if method == "remove_unique_constraint":
        table = _rb_symbol_text(positional[0], source) if positional else None
        columns = _rb_symbol_list(positional[1], source) if len(positional) > 1 else []
        if table and len(columns) == 1:
            return [{"kind": "alter_column", "table": table, "name": columns[0],
                     "changes": {"unique": False}, "file": rel_path, "line": line}]
        # By name only: which column the constraint covers is not kept.
        return [{"kind": "unsupported", "file": rel_path, "line": line,
                 "statement": f"remove_unique_constraint on {table} not modeled"}]

    if method == "remove_column":
        if len(positional) < 2:
            return []
        table = _rb_symbol_text(positional[0], source)
        col_name = _rb_symbol_text(positional[1], source)
        if not table or not col_name:
            return []
        return [{"kind": "remove_column", "table": table, "name": col_name,
                 "file": rel_path, "line": line}]

    if method in _RAILS_REMOVE_MANY:
        table = _rb_symbol_text(positional[0], source) if positional else None
        return _rails_remove_many(method, table, positional[1:], source, rel_path, line) if table else []

    if method == "drop_table":
        if not positional:
            return []
        table = _rb_symbol_text(positional[0], source)
        return [{"kind": "remove_table", "table": table, "file": rel_path, "line": line}] \
            if table else []

    if method == "rename_column":
        if len(positional) < 3:
            return []
        table = _rb_symbol_text(positional[0], source)
        old_name = _rb_symbol_text(positional[1], source)
        new_name = _rb_symbol_text(positional[2], source)
        if not table or not old_name or not new_name:
            return []
        return [{"kind": "rename_column", "table": table, "old_name": old_name,
                 "new_name": new_name, "file": rel_path, "line": line}]

    if method == "rename_table":
        if len(positional) < 2:
            return []
        old_table = _rb_symbol_text(positional[0], source)
        new_table = _rb_symbol_text(positional[1], source)
        return [{"kind": "rename_table", "old_table": old_table, "new_table": new_table,
                 "file": rel_path, "line": line}] \
            if old_table and new_table else []

    if method == "change_column":
        if len(positional) < 3:
            return []
        table = _rb_symbol_text(positional[0], source)
        col_name = _rb_symbol_text(positional[1], source)
        col_type = _rb_symbol_text(positional[2], source)
        if not table or not col_name or not col_type:
            return []
        null_kw = _rb_bool_kwarg(args, "null", source)
        changes = {"type": col_type.upper()}
        if null_kw is not None:
            changes["nullable"] = null_kw
        return [{"kind": "alter_column", "table": table, "name": col_name, "changes": changes,
                 "file": rel_path, "line": line}]

    if method == "remove_index":
        if not positional:
            return []
        table = _rb_symbol_text(positional[0], source)
        # Rails looks an index up by its columns unless it is given a name.
        name_kw = _rb_kwarg(args, "name", source)
        name = _rb_symbol_text(name_kw, source) if name_kw is not None else None
        columns_node = positional[1] if len(positional) > 1 else _rb_kwarg(args, "column", source)
        columns = _rb_symbol_list(columns_node, source) if columns_node is not None else []
        if not table or not (name or columns):
            return []
        return [{"kind": "remove_index", "table": table, "name": name, "columns": columns,
                 "file": rel_path, "line": line}]

    if method == "change_table":
        return _rails_change_table_events(call, source, rel_path)

    if method == "remove_foreign_key":
        if len(positional) < 2:
            return []
        from_table = _rb_symbol_text(positional[0], source)
        to_table = _rb_symbol_text(positional[1], source)
        if not from_table or not to_table:
            return []
        return [{"kind": "unsupported", "file": rel_path, "line": line,
                 "statement": f"remove_foreign_key({from_table}, {to_table}) not modeled "
                               "(relations are not individually addressable for removal)"}]

    if method in ("change_column_null", "change_column_default"):
        if len(positional) < 2:
            return []
        table = _rb_symbol_text(positional[0], source)
        col_name = _rb_symbol_text(positional[1], source)
        if not table or not col_name:
            return []
        if method == "change_column_null":
            if len(positional) < 3:
                return []
            changes = {"nullable": positional[2].type == "true"}
        else:
            # change_column_default(table, column, value) - the plain
            # form - OR Rails' own officially recommended reversible
            # form, change_column_default(table, column, from: ...,
            # to: ...) (a plain value has no way to be reversed on
            # rollback, so Rails' own migration guides push this form
            # specifically). `to:` is a keyword pair, not a 3rd
            # positional arg, so it was invisible to a len(positional) <
            # 3 check - not just imprecise, this whole call produced no
            # event at all. Confirmed by direct execution against the
            # real function before fixing.
            if len(positional) >= 3:
                changes = {"default": _rb_text(positional[2], source)}
            else:
                to_kwarg = _rb_kwarg(args, "to", source)
                if to_kwarg is None:
                    return []
                changes = {"default": _rb_text(to_kwarg, source)}
        return [{"kind": "alter_column", "table": table, "name": col_name, "changes": changes,
                 "file": rel_path, "line": line}]

    if method == "execute":
        if not positional:
            return []
        text = _rb_symbol_text(positional[0], source)
        if text:
            return [{"kind": "raw_sql", "sql": text, "file": rel_path, "line": line}]
        # Real gap found via audit (same shape as Django's RunSQL and
        # Alembic's op.execute, both fixed alongside this): execute is one
        # of the three explicitly "modeled" raw-SQL escape hatches this
        # module's own docstring names - a non-literal argument (a
        # variable, a heredoc, string interpolation) must not make the
        # whole call vanish with nothing recorded, unlike a genuinely
        # unrecognized Ruby method, which this module deliberately does
        # ignore without flagging (see _RAILS_KNOWN_METHODS' own
        # reasoning) to avoid noise from non-DSL calls.
        return [{"kind": "unsupported", "file": rel_path, "line": line,
                 "statement": f"execute({_rb_text(positional[0], source)}) with an unresolved argument"}]

    if method not in _RAILS_KNOWN_METHODS:
        return []

    return [{"kind": "unsupported", "file": rel_path, "line": line,
             "statement": f"{method}(...) not modeled"}]


def rails_events_from_source(source: bytes, rel_path: str) -> list[dict]:
    """One Rails migration file's real DDL events, from its raw source
    bytes - the single-file primitive extract_rails_migrations' directory
    scan is built on, also used directly by Flash Review to parse just a
    diff's changed migration file without needing it on a real local
    checkout (see scan_worker/flash_review.py's schema/endpoint context).

    Older Rails migrations (real, common in any app with years of
    history - found via a real Discourse migration from 2012) use a
    separate `def up` / `def down` pair instead of one reversible `def
    change`. `down` is rollback-only code, never applied by a real
    deploy, and must not be walked: found via that same real file
    (20120423151548_remove_last_post_id.rb, `up` removes a column,
    `down` adds it back) - without this exclusion, the down method's
    add_column was read right alongside up's remove_column, as if the
    migration both removed and re-added the same column.

    The same rollback-only shape also appears inside one `change` method
    as `reversible do |dir|; dir.up { ... }; dir.down { ... }; end` - a
    `call` node named "down" (receiver `dir`), not a `method` node, so it
    needs its own exclusion below. Without it, `dir.down`'s block was
    walked right alongside `dir.up`'s, fabricating a forward-migration
    event from code that only runs on rollback - worse than the `def
    down` case, since here it's silent even in a `def change` migration
    that never uses the separate-methods form at all.

    The exclusion is scoped to receivers bound by an actual `reversible`
    block parameter in this file (see `_rails_reversible_dir_names`) -
    matching every `<anything>.down { ... }` call by method name alone
    would also silently drop unrelated forward-migration code that
    happens to call a `.down` method on some other receiver.
    """
    events: list[dict] = []
    parser = _rb_parser()
    tree = parser.parse(source)
    dir_names = _rails_reversible_dir_names(tree.root_node, source)
    # A plain (non-reversed) push+pop here would visit sibling
    # statements in reverse source order - confirmed via a real
    # multi-statement `change` block (rename_column, rename_table,
    # drop_table all in one method): events came out drop/rename/
    # rename instead of source order, silently reordering replay.
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type in ("method", "singleton_method"):
            name_node = node.child_by_field_name("name")
            if name_node is not None and _rb_text(name_node, source) == "down":
                continue  # rollback-only code - never applied by a real deploy
        if node.type == "call":
            name = _rb_call_name(node, source)
            if name == "down" and _rb_call_receiver(node, source) in dir_names:
                continue  # dir.down { ... } inside `reversible do |dir|` - rollback-only
            if name == "revert":  # runs its block backwards, or undoes another migration
                events.append({"kind": "unsupported", "file": rel_path, "line": node.start_point[0] + 1, "statement": "revert(...) not modeled"})
                continue
            if name == "create_table":
                events.extend(_rails_create_table_events(node, source, rel_path))
                continue
            if name == "change_table":
                events.extend(_rails_change_table_events(node, source, rel_path))
                continue
            events.extend(_rails_top_level_events(node, source, rel_path))
        stack.extend(reversed(node.children))
    return events


_RAILS_SCHEMA_VERSION = re.compile(
    rb"ActiveRecord::Schema\S*\.define\(\s*(?:version:|:version\s*=>)\s*([\d_]+)"
)
# Rails leaves a table it could not write out of the file, with this comment.
_RAILS_TABLE_NOT_DUMPED = re.compile(rb"^\s*# Could not dump table", re.MULTILINE)


def _rails_schema_file_events(source: bytes, rel_path: str) -> tuple[list[dict], int, bool]:
    """What db/schema.rb declares, the version of the last migration in it, and
    whether it is complete.

    Rails rewrites this file from the live database after every migration, so
    it is the whole schema, while db/migrate often is not: applications delete
    or squash old migrations. Returns no events if it declares no tables.
    """
    version = _RAILS_SCHEMA_VERSION.search(source)
    if version is None:
        return [], 0, False
    events: list[dict] = []
    foreign_keys: list[Node] = []
    root = _rb_parser().parse(source).root_node
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "call":
            name = _rb_call_name(node, source)
            if name == "create_table":
                table_events = _rails_create_table_events(node, source, rel_path, schema_file=True)
                for event in table_events:
                    event["replace"] = not node.has_error
                events.extend(table_events)
                continue
            if name == "add_check_constraint":
                events.extend(_rails_top_level_events(node, source, rel_path))
                continue
            if name == "add_foreign_key":
                foreign_keys.append(node)
                continue
        stack.extend(reversed(node.children))
    columns = {
        e["table"]: {c["name"] for c in e["columns"]} for e in events if e["kind"] == "create_table"
    }
    if not columns:
        return [], 0, False
    for node in foreign_keys:
        args = _rb_args(node)
        names = [_rb_symbol_text(a, source) for a in args if a.type != "pair"]
        if len(names) == 2 and all(names):
            events.extend(_rails_foreign_key_events(
                names[0], names[1], args, source, rel_path, node.start_point[0] + 1,
                own_columns=columns.get(names[0], set()),
            ))
    complete = not root.has_error and _RAILS_TABLE_NOT_DUMPED.search(source) is None
    return events, int(version.group(1).replace(b"_", b"")), complete


def _read_rails_schema_file(repo_path: Path, directory: str) -> tuple[str, list[dict], int, bool]:
    """The schema.rb beside a db/migrate directory: its path, and what
    _rails_schema_file_events says of it."""
    schema_file = (repo_path / directory).parent / "schema.rb"
    rel_path = schema_file.relative_to(repo_path).as_posix()
    if schema_file.is_symlink() or not schema_file.is_file():
        return rel_path, [], 0, False
    try:
        return rel_path, *_rails_schema_file_events(schema_file.read_bytes(), rel_path)
    except OSError:
        return rel_path, [], 0, False


def rails_schema_version(repo_path: Path, directory: Path) -> int:
    """The last migration in `directory` that a complete db/schema.rb already
    contains, or -1 if there is no such file."""
    rel_path = directory.relative_to(repo_path).as_posix()
    if rel_path != "db/migrate" and not rel_path.endswith("/db/migrate"):
        return -1
    _, events, version, complete = _read_rails_schema_file(repo_path, rel_path)
    return version if events and complete else -1


def rails_migration_version(path: Path) -> int:
    digits = path.name.split("_", 1)[0]
    return int(digits) if digits.isdigit() else 0


def extract_rails_migrations(
    repo_path: Path, migration_directories: list[str]
) -> tuple[list[dict], list[str]]:
    """Rails' schema: db/schema.rb when there is one, plus any migration newer
    than it. Without a usable schema file, every migration is replayed. With an
    incomplete one, every migration is replayed and the tables it does describe
    replace what they produced."""
    events: list[dict] = []
    sources: list[str] = []
    directories = [d for d in migration_directories if d == "db/migrate" or d.endswith("/db/migrate")]
    if not any(repo_path / d == repo_path / "db/migrate" for d in directories):
        # Applications can delete every old migration and keep only schema.rb.
        directories.append("db/migrate")
    for directory in directories:
        files = sorted(
            (f for f in (repo_path / directory).glob("*.rb") if f.is_file() and not f.is_symlink()),
            key=lambda p: p.relative_to(repo_path).as_posix(),
        )
        schema_path, schema_events, version, complete = _read_rails_schema_file(repo_path, directory)
        if schema_events:
            sources.append(schema_path)
            if complete:
                # The state the newer files build on, so it comes before them.
                replay_as = directory
                files = [f for f in files if rails_migration_version(f) > version]
            else:
                # After the migrations it includes ("~" sorts after "_").
                replay_as = f"{directory}/{version}~"
                for event in schema_events:
                    # A table cut off half way does not replace a whole one.
                    event.setdefault("replace", True)
                schema_events.append(
                    {"kind": "unsupported", "file": schema_path, "line": 1,
                     "statement": "the schema file is incomplete, so tables may be missing"}
                )
            schema_events[0]["replay_as"] = replay_as
            events.extend(schema_events)
        for path in files:
            rel_path = path.relative_to(repo_path).as_posix()
            source = read_bytes_or_none(path)
            if source is None:
                continue
            sources.append(rel_path)
            events.extend(rails_events_from_source(source, rel_path))
    return events, sources


# ---------------------------------------------------------------------------
# Laravel (PHP)
# ---------------------------------------------------------------------------

_LARAVEL_ID_TYPES: dict[str, tuple[str, str]] = {
    "id": ("id", "BIGINT"),
    "increments": ("id", "INTEGER"),
    "bigIncrements": ("id", "BIGINT"),
    "smallIncrements": ("id", "SMALLINT"),
    "tinyIncrements": ("id", "TINYINT"),
    "mediumIncrements": ("id", "INTEGER"),
}

_LARAVEL_COLUMN_TYPES: dict[str, str] = {
    "string": "VARCHAR",
    "char": "CHAR",
    "text": "TEXT",
    "tinyText": "TEXT",
    "mediumText": "TEXT",
    "longText": "TEXT",
    "integer": "INTEGER",
    "tinyInteger": "TINYINT",
    "smallInteger": "SMALLINT",
    "mediumInteger": "INTEGER",
    "bigInteger": "BIGINT",
    "unsignedInteger": "INTEGER",
    "unsignedTinyInteger": "TINYINT",
    "unsignedSmallInteger": "SMALLINT",
    "unsignedMediumInteger": "INTEGER",
    "unsignedBigInteger": "BIGINT",
    "float": "FLOAT",
    "double": "DOUBLE",
    "decimal": "DECIMAL",
    "unsignedDecimal": "DECIMAL",
    "boolean": "BOOLEAN",
    "date": "DATE",
    "dateTime": "DATETIME",
    "dateTimeTz": "DATETIME",
    "timestamp": "TIMESTAMP",
    "timestampTz": "TIMESTAMP",
    "time": "TIME",
    "timeTz": "TIME",
    "year": "INTEGER",
    "json": "JSON",
    "jsonb": "JSONB",
    "binary": "BINARY",
    "enum": "VARCHAR",
    "set": "VARCHAR",
    "ipAddress": "VARCHAR",
    "macAddress": "VARCHAR",
    "uuid": "UUID",
    "ulid": "CHAR",
    "foreignId": "BIGINT",
    "foreignUuid": "UUID",
    "foreignUlid": "CHAR",
}

_LARAVEL_ON_DELETE_SHORTCUTS: dict[str, str] = {
    "cascadeOnDelete": "CASCADE",
    "nullOnDelete": "SET NULL",
    "restrictOnDelete": "RESTRICT",
    "noActionOnDelete": "NO ACTION",
}

_LARAVEL_ON_UPDATE_SHORTCUTS: dict[str, str] = {
    "cascadeOnUpdate": "CASCADE",
    "nullOnUpdate": "SET NULL",
    "restrictOnUpdate": "RESTRICT",
    "noActionOnUpdate": "NO ACTION",
}

_LARAVEL_NOOP_MODIFIERS = frozenset({
    "after", "autoIncrement", "charset", "collation", "comment",
    "first", "from", "invisible", "storedAs", "unsigned", "useCurrentOnUpdate",
    "virtualAs",
})


def _php_parser() -> Parser:
    parser = Parser()
    parser.language = PHP_LANGUAGE
    return parser


def _php_text(node: Node, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode(errors="replace")


def _php_string_text(node: Node | None, source: bytes) -> str | None:
    """Extract literal text from a non-interpolated PHP string node."""
    if node is None:
        return None
    if node.type == "string":
        parts = [_php_text(c, source) for c in node.children if c.type == "string_content"]
        return "".join(parts)
    if node.type == "encapsed_string":
        parts: list[str] = []
        for child in node.children:
            if child.type == "string_content":
                parts.append(_php_text(child, source))
            elif child.is_named:
                return None
        return "".join(parts)
    return None


def _php_string_list(node: Node | None, source: bytes) -> list[str] | None:
    if node is None:
        return None
    single = _php_string_text(node, source)
    if single is not None:
        return [single]
    if node.type != "array_creation_expression":
        return None
    items: list[str] = []
    for elem in node.children:
        if elem.type != "array_element_initializer":
            continue
        named = [c for c in elem.children if c.is_named]
        if len(named) != 1:
            return None
        text = _php_string_text(named[0], source)
        if text is None:
            return None
        items.append(text)
    return items


def _php_scalar_default(node: Node | None, source: bytes) -> str | None:
    if node is None:
        return None
    if node.type == "null" or _php_text(node, source).lower() == "null":
        return None
    text = _php_string_text(node, source)
    if text is not None and node.type in ("string", "encapsed_string"):
        return text
    return _php_text(node, source)


def _php_call_args(call: Node) -> list[Node]:
    args_node = call.child_by_field_name("arguments")
    if args_node is None:
        return []
    result: list[Node] = []
    for child in args_node.children:
        if child.type != "argument":
            continue
        named = [c for c in child.children if c.is_named]
        if named:
            result.append(named[-1])
    return result


def _php_class_to_fk_column(node: Node, source: bytes) -> str | None:
    """Convert `User::class` or `App\\Models\\BlogPost::class` -> `user_id` / `blog_post_id`."""
    if node.type != "class_constant_access_expression":
        return None
    named = [c for c in node.children if c.is_named]
    if len(named) < 2 or _php_text(named[-1], source) != "class":
        return None
    raw_name = _php_text(named[0], source).rsplit("\\", 1)[-1]
    if not raw_name:
        return None
    # Laravel's Str::snake puts an underscore before every capital, so APIKey is a_p_i_key.
    snake = re.sub(r"(.)(?=[A-Z])", r"\1_", raw_name).lower()
    return f"{snake}_id"


def _php_member_chain(expr: Node, target_var: str, source: bytes) -> list[tuple[str, list[Node], Node]] | None:
    """Unwind `$table->col(...)->modifier(...)` into [(method, args, node), ...]."""
    chain: list[tuple[str, list[Node], Node]] = []
    cur: Node | None = expr
    while cur is not None and cur.type == "member_call_expression":
        name_node = cur.child_by_field_name("name")
        obj_node = cur.child_by_field_name("object")
        if name_node is None or obj_node is None:
            return None
        chain.append((_php_text(name_node, source), _php_call_args(cur), cur))
        cur = obj_node
    if cur is None or cur.type != "variable_name" or _php_text(cur, source) != target_var:
        return None
    chain.reverse()
    return chain


def _php_schema_call(expr: Node, source: bytes) -> tuple[str, list[Node], Node] | None:
    """Match `Schema::method(...)` or `Schema::connection(...)->method(...)`."""
    call = expr
    if call.type == "member_call_expression":
        obj = call.child_by_field_name("object")
        name = call.child_by_field_name("name")
        if obj is None or name is None or obj.type != "scoped_call_expression":
            return None
        inner = _php_schema_call(obj, source)
        if inner is None or inner[0] != "connection":
            return None
        return _php_text(name, source), _php_call_args(call), call
    if call.type != "scoped_call_expression":
        return None
    scope = call.child_by_field_name("scope")
    name = call.child_by_field_name("name")
    if scope is None or name is None:
        return None
    scope_name = _php_text(scope, source).lstrip("\\").rsplit("\\", 1)[-1]
    if scope_name != "Schema":
        return None
    return _php_text(name, source), _php_call_args(call), call


def _laravel_fk_target_from_col(col_name: str, args: list[Node], source: bytes) -> tuple[str, str]:
    """Resolve `(to_table, to_column)` for `->constrained(...)`."""
    explicit_table = _php_string_text(args[0], source) if len(args) >= 1 else None
    explicit_col = _php_string_text(args[1], source) if len(args) >= 2 else None
    to_col = explicit_col or "id"
    if explicit_table:
        return explicit_table, to_col
    stem = col_name
    for suffix in ("_id", "_uuid", "_ulid"):
        if stem.endswith(suffix) and len(stem) > len(suffix):
            stem = stem[: -len(suffix)]
            break
    return _pluralize(stem), to_col


def _laravel_blueprint_param(closure: Node, source: bytes) -> tuple[str, Node] | None:
    if closure.type not in ("anonymous_function", "arrow_function"):
        return None
    params = closure.child_by_field_name("parameters")
    body = closure.child_by_field_name("body")
    if body is None:
        return None
    var_name = "$table"
    if params is not None:
        for param in params.children:
            if param.type in ("simple_parameter", "variadic_parameter"):
                name_node = param.child_by_field_name("name")
                if name_node is not None:
                    var_name = _php_text(name_node, source)
                    break
    return var_name, body


def _laravel_apply_modifiers(
    col: dict,
    modifiers: list[tuple[str, list[Node], Node]],
    table: str,
    rel_path: str,
    line: int,
    source: bytes,
) -> tuple[dict | None, list[dict], bool]:
    """Apply chained modifiers (`nullable`, `unique`, `default`, `constrained`, ...) to a column."""
    relation: dict | None = None
    extra_events: list[dict] = []
    ref_table: str | None = None
    ref_col: str = "id"
    on_delete: str | None = None
    on_update: str | None = None
    has_change = False

    for mod_name, mod_args, _ in modifiers:
        if mod_name == "nullable":
            flag = _php_text(mod_args[0], source).lower() if mod_args else "true"
            col["nullable"] = flag != "false"
        elif mod_name == "unique":
            col["unique"] = True
            unique_name = _php_string_text(mod_args[0], source) if mod_args else None
            if unique_name:
                extra_events.append(
                    {
                        "kind": "create_index",
                        "table": table,
                        "name": unique_name,
                        "columns": [col["name"]],
                        "unique": True,
                        "file": rel_path,
                        "line": line,
                    }
                )
        elif mod_name == "primary":
            col["primary_key"] = True
            col["nullable"] = False
        elif mod_name == "default":
            if mod_args:
                col["default"] = _php_scalar_default(mod_args[0], source)
        elif mod_name == "useCurrent":
            col["default"] = "CURRENT_TIMESTAMP"
        elif mod_name == "index":
            idx_name = _php_string_text(mod_args[0], source) if mod_args else None
            extra_events.append(
                {
                    "kind": "create_index",
                    "table": table,
                    "name": idx_name or f"{table}_{col['name']}_index",
                    "columns": [col["name"]],
                    "unique": False,
                    "file": rel_path,
                    "line": line,
                }
            )
        elif mod_name == "constrained":
            ref_table, ref_col = _laravel_fk_target_from_col(col["name"], mod_args, source)
        elif mod_name == "references":
            if mod_args:
                ref_col = _php_string_text(mod_args[0], source) or "id"
        elif mod_name == "on":
            if mod_args:
                ref_table = _php_string_text(mod_args[0], source)
        elif mod_name == "onDelete":
            if mod_args:
                action = _php_string_text(mod_args[0], source)
                if action:
                    on_delete = action.upper()
        elif mod_name == "onUpdate":
            if mod_args:
                action = _php_string_text(mod_args[0], source)
                if action:
                    on_update = action.upper()
        elif mod_name in _LARAVEL_ON_DELETE_SHORTCUTS:
            on_delete = _LARAVEL_ON_DELETE_SHORTCUTS[mod_name]
        elif mod_name in _LARAVEL_ON_UPDATE_SHORTCUTS:
            on_update = _LARAVEL_ON_UPDATE_SHORTCUTS[mod_name]
        elif mod_name == "change":
            has_change = True
        elif mod_name in _LARAVEL_NOOP_MODIFIERS:
            continue
        else:
            extra_events.append(
                {"kind": "unsupported", "file": rel_path, "line": line, "statement": f"->{mod_name}()"}
            )

    if ref_table:
        relation = {
            "from_column": col["name"],
            "to_table": ref_table,
            "to_column": ref_col,
            "on_delete": on_delete,
            "file": rel_path,
            "line": line,
        }
        if on_update:
            relation["on_update"] = on_update

    return relation, extra_events, has_change


def _laravel_blueprint_statement(
    stmt: Node,
    table: str,
    param_var: str,
    source: bytes,
    rel_path: str,
    is_create: bool,
) -> tuple[list[dict], list[dict], list[dict], list[str]]:
    """Parse one `$table->...` statement inside `Schema::create` or `Schema::table`.

    Returns `(columns, relations, events, primary_cols)`.
    """
    if stmt.type == "expression_statement":
        expr = next((c for c in stmt.children if c.is_named), None)
    else:
        # An arrow function's body is the bare expression, not a statement.
        expr = stmt
    if expr is None or expr.type != "member_call_expression":
        return [], [], [], []
    chain = _php_member_chain(expr, param_var, source)
    if not chain:
        return [], [], [], []

    method, args, call_node = chain[0]
    modifiers = chain[1:]
    line = call_node.start_point.row + 1
    columns: list[dict] = []
    relations: list[dict] = []
    events: list[dict] = []
    primary_cols: list[str] = []

    if method in _LARAVEL_ID_TYPES:
        default_name, sql_type = _LARAVEL_ID_TYPES[method]
        col_name = (_php_string_text(args[0], source) if args else None) or default_name
        col = {
            "name": col_name,
            "type": sql_type,
            "primary_key": True,
            "nullable": False,
            "unique": False,
            "default": None,
            "file": rel_path,
            "line": line,
        }
        rel, extra, has_change = _laravel_apply_modifiers(col, modifiers, table, rel_path, line, source)
        if not is_create and has_change:
            events.append({"kind": "unsupported", "file": rel_path, "line": line, "statement": _php_text(expr, source)})
            return columns, relations, events, primary_cols
        columns.append(col)
        if rel:
            relations.append(rel)
        events.extend(extra)
        return columns, relations, events, primary_cols

    if method in ("timestamps", "timestampsTz", "nullableTimestamps"):
        for col_name in ("created_at", "updated_at"):
            columns.append(
                {
                    "name": col_name,
                    "type": "TIMESTAMP",
                    "primary_key": False,
                    "nullable": True,
                    "unique": False,
                    "default": None,
                    "file": rel_path,
                    "line": line,
                }
            )
        return columns, relations, events, primary_cols

    if method in ("softDeletes", "softDeletesTz", "softDeletesDatetime"):
        col_name = (_php_string_text(args[0], source) if args else None) or "deleted_at"
        sql_type = "DATETIME" if method == "softDeletesDatetime" else "TIMESTAMP"
        columns.append(
            {
                "name": col_name,
                "type": sql_type,
                "primary_key": False,
                "nullable": True,
                "unique": False,
                "default": None,
                "file": rel_path,
                "line": line,
            }
        )
        return columns, relations, events, primary_cols

    if method == "rememberToken":
        columns.append(
            {
                "name": "remember_token",
                "type": "VARCHAR",
                "primary_key": False,
                "nullable": True,
                "unique": False,
                "default": None,
                "file": rel_path,
                "line": line,
            }
        )
        return columns, relations, events, primary_cols

    if method in ("morphs", "nullableMorphs", "uuidMorphs", "nullableUuidMorphs", "ulidMorphs", "nullableUlidMorphs"):
        prefix = _php_string_text(args[0], source) if args else None
        if prefix:
            nullable = method.startswith("nullable")
            id_type = "UUID" if "Uuid" in method else ("CHAR" if "Ulid" in method else "BIGINT")
            columns.append(
                {
                    "name": f"{prefix}_type",
                    "type": "VARCHAR",
                    "primary_key": False,
                    "nullable": nullable,
                    "unique": False,
                    "default": None,
                    "file": rel_path,
                    "line": line,
                }
            )
            columns.append(
                {
                    "name": f"{prefix}_id",
                    "type": id_type,
                    "primary_key": False,
                    "nullable": nullable,
                    "unique": False,
                    "default": None,
                    "file": rel_path,
                    "line": line,
                }
            )
            return columns, relations, events, primary_cols

    if method in _LARAVEL_COLUMN_TYPES or method == "foreignIdFor":
        if method == "foreignIdFor":
            explicit_col = _php_string_text(args[1], source) if len(args) >= 2 else None
            col_name = explicit_col or (_php_class_to_fk_column(args[0], source) if args else None)
            sql_type = "BIGINT"
        else:
            col_name = _php_string_text(args[0], source) if args else ("uuid" if method == "uuid" else ("ulid" if method == "ulid" else None))
            sql_type = _LARAVEL_COLUMN_TYPES[method]

        if not col_name:
            events.append({"kind": "unsupported", "file": rel_path, "line": line, "statement": _php_text(expr, source)})
            return columns, relations, events, primary_cols

        col = {
            "name": col_name,
            "type": sql_type,
            "primary_key": False,
            "nullable": False,
            "unique": False,
            "default": None,
            "file": rel_path,
            "line": line,
        }
        rel, extra, has_change = _laravel_apply_modifiers(col, modifiers, table, rel_path, line, source)
        if not is_create and has_change:
            events.append({"kind": "unsupported", "file": rel_path, "line": line, "statement": _php_text(expr, source)})
            return columns, relations, events, primary_cols
        columns.append(col)
        if rel:
            relations.append(rel)
        events.extend(extra)
        return columns, relations, events, primary_cols

    if method == "foreign":
        fk_cols = _php_string_list(args[0], source) if args else None
        ref_cols: list[str] | None = None
        ref_table: str | None = None
        on_delete: str | None = None
        for mod_name, mod_args, _ in modifiers:
            if mod_name == "references" and mod_args:
                ref_cols = _php_string_list(mod_args[0], source)
            elif mod_name == "on" and mod_args:
                ref_table = _php_string_text(mod_args[0], source)
            elif mod_name == "onDelete" and mod_args:
                act = _php_string_text(mod_args[0], source)
                if act:
                    on_delete = act.upper()
            elif mod_name in _LARAVEL_ON_DELETE_SHORTCUTS:
                on_delete = _LARAVEL_ON_DELETE_SHORTCUTS[mod_name]
        if fk_cols and ref_table:
            targets = ref_cols or ["id"] * len(fk_cols)
            for idx_pos, from_col in enumerate(fk_cols):
                to_col = targets[idx_pos] if idx_pos < len(targets) else targets[0]
                relations.append(
                    {
                        "from_column": from_col,
                        "to_table": ref_table,
                        "to_column": to_col,
                        "on_delete": on_delete,
                        "file": rel_path,
                        "line": line,
                    }
                )
        else:
            events.append({"kind": "unsupported", "file": rel_path, "line": line, "statement": _php_text(expr, source)})
        return columns, relations, events, primary_cols

    if method in ("index", "unique"):
        cols = _php_string_list(args[0], source) if args else None
        explicit_name = _php_string_text(args[1], source) if len(args) >= 2 else None
        if cols:
            idx_name = explicit_name or f"{table}_{'_'.join(cols)}_{method}"
            events.append(
                {
                    "kind": "create_index",
                    "table": table,
                    "name": idx_name,
                    "columns": cols,
                    "unique": method == "unique",
                    "file": rel_path,
                    "line": line,
                }
            )
        else:
            events.append({"kind": "unsupported", "file": rel_path, "line": line, "statement": _php_text(expr, source)})
        return columns, relations, events, primary_cols

    if method == "primary":
        cols = _php_string_list(args[0], source) if args else None
        if cols:
            primary_cols.extend(cols)
        else:
            events.append({"kind": "unsupported", "file": rel_path, "line": line, "statement": _php_text(expr, source)})
        return columns, relations, events, primary_cols

    implied = {"dropSoftDeletes": ["deleted_at"], "dropSoftDeletesTz": ["deleted_at"], "dropTimestamps": ["created_at", "updated_at"],
               "dropTimestampsTz": ["created_at", "updated_at"], "dropRememberToken": ["remember_token"]}.get(method)
    if implied and not args:
        events.extend({"kind": "remove_column", "table": table, "name": name, "file": rel_path, "line": line} for name in implied)
        return columns, relations, events, primary_cols

    if method in ("dropColumn", "removeColumn", "dropConstrainedForeignId", "dropSoftDeletes"):
        names: list[str] = []
        ok = bool(args)
        for arg in args:
            parsed = _php_string_list(arg, source)
            if not parsed:
                ok = False
                break
            names.extend(parsed)
        if ok and names:
            for col_name in names:
                events.append(
                    {"kind": "remove_column", "table": table, "name": col_name, "file": rel_path, "line": line}
                )
        else:
            events.append({"kind": "unsupported", "file": rel_path, "line": line, "statement": _php_text(expr, source)})
        return columns, relations, events, primary_cols

    if method == "renameColumn":
        old_name = _php_string_text(args[0], source) if len(args) >= 1 else None
        new_name = _php_string_text(args[1], source) if len(args) >= 2 else None
        if old_name and new_name:
            events.append(
                {
                    "kind": "rename_column",
                    "table": table,
                    "old_name": old_name,
                    "new_name": new_name,
                    "file": rel_path,
                    "line": line,
                }
            )
        else:
            events.append({"kind": "unsupported", "file": rel_path, "line": line, "statement": _php_text(expr, source)})
        return columns, relations, events, primary_cols

    if method in ("dropIndex", "dropUnique"):
        suffix = "unique" if method == "dropUnique" else "index"
        explicit = _php_string_text(args[0], source) if args else None
        idx_name = explicit
        if idx_name is None and args:
            cols = _php_string_list(args[0], source)
            if cols:
                idx_name = f"{table}_{'_'.join(cols)}_{suffix}"
        if idx_name:
            events.append(
                {"kind": "remove_index", "table": table, "name": idx_name, "file": rel_path, "line": line}
            )
        else:
            events.append({"kind": "unsupported", "file": rel_path, "line": line, "statement": _php_text(expr, source)})
        return columns, relations, events, primary_cols

    events.append({"kind": "unsupported", "file": rel_path, "line": line, "statement": _php_text(expr, source)})
    return columns, relations, events, primary_cols


def _laravel_body_statements(closure: Node, body: Node) -> list[Node]:
    # `fn ($table) => $table->id()` has a single expression for its body.
    if closure.type == "arrow_function":
        return [body]
    return list(body.children)


def _laravel_create_events(
    table: str, closure: Node, call_line: int, source: bytes, rel_path: str
) -> list[dict]:
    parsed = _laravel_blueprint_param(closure, source)
    if parsed is None:
        return [
            {
                "kind": "create_table",
                "table": table,
                "file": rel_path,
                "line": call_line,
                "columns": [],
                "relations": [],
            }
        ]
    param_var, body = parsed
    columns: list[dict] = []
    relations: list[dict] = []
    trailing_events: list[dict] = []
    pk_names: set[str] = set()

    for stmt in _laravel_body_statements(closure, body):
        cols, rels, evs, pks = _laravel_blueprint_statement(stmt, table, param_var, source, rel_path, is_create=True)
        columns.extend(cols)
        relations.extend(rels)
        trailing_events.extend(evs)
        pk_names.update(pks)

    if pk_names:
        for col in columns:
            if col["name"] in pk_names:
                col["primary_key"] = True
                col["nullable"] = False

    return [
        {
            "kind": "create_table",
            "table": table,
            "file": rel_path,
            "line": call_line,
            "columns": columns,
            "relations": relations,
        },
        *trailing_events,
    ]


def _laravel_table_events(
    table: str, closure: Node, source: bytes, rel_path: str
) -> list[dict]:
    parsed = _laravel_blueprint_param(closure, source)
    if parsed is None:
        return []
    param_var, body = parsed
    events: list[dict] = []
    pk_events: list[dict] = []

    for stmt in _laravel_body_statements(closure, body):
        cols, rels, evs, pks = _laravel_blueprint_statement(stmt, table, param_var, source, rel_path, is_create=False)
        for pk_name in pks:
            pk_events.append(
                {
                    "kind": "alter_column",
                    "table": table,
                    "name": pk_name,
                    "changes": {"primary_key": True, "nullable": False},
                    "file": rel_path,
                    "line": stmt.start_point.row + 1,
                }
            )
        rel_by_col = {r["from_column"]: r for r in rels}
        for col in cols:
            rel = rel_by_col.pop(col["name"], None)
            events.append(
                {
                    "kind": "add_column",
                    "table": table,
                    "file": rel_path,
                    "line": col["line"],
                    "column": col,
                    "relation": rel,
                }
            )
        for rel in rel_by_col.values():
            events.append(
                {
                    "kind": "add_relation",
                    "table": table,
                    "file": rel_path,
                    "line": rel["line"],
                    "relation": rel,
                }
            )
        events.extend(evs)

    # After the whole closure, so a column added in it can be made primary.
    events.extend(pk_events)
    return events


def _laravel_walk_node(node: Node, source: bytes, rel_path: str, events: list[dict]) -> None:
    if node.type == "method_declaration":
        name_node = node.child_by_field_name("name")
        if name_node is not None and _php_text(name_node, source).lower() == "down":
            return

    if node.type == "expression_statement":
        expr = next((c for c in node.children if c.is_named), None)
        if expr is not None:
            schema_call = _php_schema_call(expr, source)
            if schema_call is not None:
                op_name, args, call_node = schema_call
                line = call_node.start_point.row + 1
                if op_name == "create" and len(args) >= 2:
                    table = _php_string_text(args[0], source)
                    if table:
                        events.extend(_laravel_create_events(table, args[1], line, source, rel_path))
                        return
                elif op_name == "table" and len(args) >= 2:
                    table = _php_string_text(args[0], source)
                    if table:
                        events.extend(_laravel_table_events(table, args[1], source, rel_path))
                        return
                elif op_name in ("drop", "dropIfExists") and args:
                    table = _php_string_text(args[0], source)
                    if table:
                        events.append({"kind": "remove_table", "table": table, "file": rel_path, "line": line})
                        return
                elif op_name == "rename" and len(args) >= 2:
                    old_table = _php_string_text(args[0], source)
                    new_table = _php_string_text(args[1], source)
                    if old_table and new_table:
                        events.append(
                            {
                                "kind": "rename_table",
                                "old_table": old_table,
                                "new_table": new_table,
                                "file": rel_path,
                                "line": line,
                            }
                        )
                        return
                elif op_name == "dropColumns" and len(args) >= 2:
                    table = _php_string_text(args[0], source)
                    cols = _php_string_list(args[1], source)
                    if table and cols:
                        for col_name in cols:
                            events.append(
                                {"kind": "remove_column", "table": table, "name": col_name, "file": rel_path, "line": line}
                            )
                        return
                events.append({"kind": "unsupported", "file": rel_path, "line": line, "statement": _php_text(expr, source)})
                return

            if expr.type == "scoped_call_expression":
                scope = expr.child_by_field_name("scope")
                name = expr.child_by_field_name("name")
                if scope is not None and name is not None:
                    scope_name = _php_text(scope, source).lstrip("\\").rsplit("\\", 1)[-1]
                    if scope_name == "DB" and _php_text(name, source) in ("statement", "unprepared"):
                        events.append(
                            {
                                "kind": "unsupported",
                                "file": rel_path,
                                "line": expr.start_point.row + 1,
                                "statement": _php_text(expr, source),
                            }
                        )
                        return

    for child in node.children:
        if child.is_named:
            _laravel_walk_node(child, source, rel_path, events)


def laravel_events_from_source(source: bytes, rel_path: str) -> list[dict]:
    """Extract schema events from a single Laravel PHP migration source."""
    tree = _php_parser().parse(source)
    events: list[dict] = []
    _laravel_walk_node(tree.root_node, source, rel_path, events)
    return events


def extract_laravel_migrations(
    repo_path: Path, migration_directories: list[str]
) -> tuple[list[dict], list[str]]:
    """Extract schema events and source file paths from Laravel PHP migrations."""
    repo_root = repo_path.resolve()
    events: list[dict] = []
    sources: list[str] = []
    seen_files: set[str] = set()

    for rel_dir in migration_directories:
        dir_path = repo_path / rel_dir
        if dir_path.is_symlink() or not dir_path.is_dir():
            continue
        try:
            if not dir_path.resolve().is_relative_to(repo_root):
                continue
        except OSError:
            continue
        for php_file in sorted(dir_path.rglob("*.php")):
            if php_file.is_symlink() or not php_file.is_file():
                continue
            try:
                if not php_file.resolve().is_relative_to(repo_root):
                    continue
                source = php_file.read_bytes()
            except OSError:
                continue
            try:
                rel_path = php_file.resolve().relative_to(repo_root).as_posix()
            except ValueError:
                continue
            if rel_path in seen_files:
                continue
            seen_files.add(rel_path)
            file_events = laravel_events_from_source(source, rel_path)
            if file_events:
                sources.append(rel_path)
                events.extend(file_events)

    return events, sources
