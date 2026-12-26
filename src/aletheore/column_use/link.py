"""Which lines of code use a database column.

A use needs a model: a query on the model, an object the code shows to be one, or a relation from either. A variable that is only
named like a model (`user.nick`) is a guess, and so is `self.nick` when the class has its own member called `nick`."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace

from tree_sitter import Node

from aletheore.column_use.models import Model, _singular, in_namespace, snake
from aletheore.column_use.sql import Subquery, subqueries
from aletheore.column_use.syntax import Arg, Expr, SourceFile, expr, last_name

# What a call on a model or a query gives back: one object, or another query or collection.
_ONE = frozenset(
    "get first last find find_by find_by! create create! build new findOrFail firstOrFail firstOrNew firstOrCreate firstWhere one "
    "one_or_none first_or_404 get_or_404 one_or_404 earliest find_or_initialize_by find_or_create_by find_or_create_by! first! take last! sole "
    "make updateOrCreate forceCreate aget afirst acreate scalar_one scalar_one_or_none newInstance findOrNew create_or_find_by".split())
_MANY = frozenset(
    "filter exclude order_by all where order limit includes joins left_joins left_outer_joins preload eager_load not distinct select_related "
    "prefetch_related with orderBy orderByDesc latest oldest query newQuery orWhere whereIn whereNotIn whereNull whereNotNull whereHas "
    "whereBetween whereDate filter_by options only defer annotate using select reorder offset group having references unscoped active each "
    "lock skip cursor lazy iterator find_each to_a reverse merge or limitBy select_for_update whereKey when withTrashed onlyTrashed "
    "withoutGlobalScopes withoutGlobalScope scopes join outerjoin leftJoin load rewhere strict_loading none paginate simplePaginate get_queryset "
    "in_batches find_in_batches withCount groupBy unique sort_by sortBy sortByDesc select_from values_at compact readonly chunk".split())
_ITSELF = frozenset("reload fresh refresh load replicate loadMissing lock! tap".split())

# Calls whose arguments name columns.
_ASKS = _ONE | _MANY | frozenset(
    "update update! update_all update_columns update_column update_attribute pluck pick values values_list increment decrement increment! "
    "decrement! sum max min avg average maximum minimum count bulk_update get_or_create update_or_create exists? exists assign_attributes "
    "forceFill fill value aggregate insert touch keyBy upsert insert_all upsert_all whereColumn whereKeyNot write_attribute read_attribute "
    "getAttribute setAttribute isDirty wasChanged whereNot orWhereIn orWhereNull orWhereNotNull addSelect calculate "
    "update_attributes update_attributes! toggle! insert_all! orderByRaw whereRaw selectRaw makeHidden makeVisible reorderBy".split())
_ASKS_IN_CLASS = frozenset("validates validates_presence_of validates_uniqueness_of validates_length_of validates_format_of encrypts serialize enum".split())
_ALL_ARGUMENTS = frozenset(
    "select pluck pick order reorder group values values_list only defer order_by distinct isDirty wasChanged addSelect select_related "
    "references groupBy _expression validates validates_presence_of validates_uniqueness_of encrypts makeHidden makeVisible sum increment! upsert".split())
# Safe to read `table.column` from even when nothing shows what is being queried.
_ALWAYS_A_QUERY = re.compile(r"(or)?where\w*|order\w*|reorder|select\w*|addSelect|(left|right|cross|inner)?join\w*|pluck|group\w*|having\w*|references|on", re.I)
# Calls that take columns by name, found by a word in their own name (`buildWhere`, `joinSub`, `ForeignKey`).
_TAKES_COLUMNS = re.compile(r"where|order|select|join|column|group_?by|having|foreign_?key|^on$|^get$", re.I)
_QUALIFIED = re.compile(r"(\w+)\.(\w+)(?:\s+(?:as\s+\w+|asc|desc))?", re.I)
_ON_THE_OBJECT = re.compile(r"(before|after|around)_\w+|validate|with_options")  # Rails callbacks: their block runs on the object
_DJANGO_EXPRESSIONS = frozenset("Q F Count Sum Max Min Avg When Coalesce Lower Upper Length Cast Concat Func Subquery Exists Prefetch".split())
_ALIASES = frozenset(("annotate", "aggregate", "alias", "values", "values_list"))  # Django: their keywords name computed values
_SELECTS = re.compile(r"select|with(Count|Sum|Min|Max|Avg|Exists)", re.I)
_LITERALS = frozenset("dictionary list string integer float none true false nil hash array null boolean array_creation_expression encapsed_string set "
                      "concatenated_string list_comprehension dictionary_comprehension".split())
_FUNCTIONS = frozenset("function_definition method singleton_method method_declaration lambda anonymous_function arrow_function block do_block".split())
_WHOLE = frozenset("function_definition class_definition method singleton_method class module method_declaration class_declaration trait_declaration".split())
_CALLS = frozenset("call member_call_expression nullsafe_member_call_expression scoped_call_expression function_call_expression".split())
_ATTRIBUTES = frozenset("attribute member_access_expression nullsafe_member_access_expression".split())


@dataclass(frozen=True)
class Use:
    """`link`: query, object, relation or name. `certainty`: used, or possible."""

    table: str
    column: str
    file: str
    line: int
    text: str
    link: str
    certainty: str


@dataclass(frozen=True, slots=True)
class _Known:
    """What a value is: `shape` one (an object), many (a query or collection) or class. `guess` when only a name says so."""

    shape: str
    model: str
    guess: bool = False
    related: bool = False
    aliases: frozenset[str] = frozenset()  # names that a query gave to computed values
    loaded: bool = False  # Laravel: a collection already read, so its methods read the objects and not the database


class _Fields:
    """What a class's fields hold, worked out the first time one is asked for."""

    def __init__(self, read: Callable[[], dict[str, _Known]] = dict):
        self._read, self._values = read, None

    def get(self, name: str) -> _Known | None:
        if self._values is None:
            self._values = self._read()
        return self._values.get(name)


class _Scope:
    """The variables of one function. `owner` is the model whose class we are in; `instance` whether `self` is an object of it."""

    __slots__ = ("vars", "owner", "instance", "fields")

    def __init__(self, vars_: dict[str, _Known | None], owner: str | None, instance: bool, fields: _Fields):
        self.vars, self.owner, self.instance, self.fields = vars_, owner, instance, fields

    def copy(self) -> _Scope:
        return _Scope(dict(self.vars), self.owner, self.instance, self.fields)


def _walk(node: Node) -> Iterator[Node]:
    stack = [node]
    while stack:
        item = stack.pop()
        yield item
        stack.extend(reversed(item.named_children))


class _Linker:
    def __init__(self, models: dict[str, Model], wanted: set[tuple[str, str]], named: re.Pattern[bytes], modules: dict[str, SourceFile] | None = None,
                 dropped: dict[tuple[str, str], str | None] | None = None):
        self.dropped = dropped or {}
        self.models, self.wanted, self.named = models, wanted, named
        self.modules, self.resolved = modules or {}, {}
        self.by_table: dict[str, str] = {}
        guesses: dict[str, set[str]] = {}
        for name, model in models.items():
            self.by_table.setdefault(model.table, name)
            word = snake(name)
            guesses.setdefault(_singular(word) if word == model.table else word, set()).add(name)
        self.guesses = {word: next(iter(names)) for word, names in guesses.items() if len(names) == 1}
        self.uses: dict[tuple[str, str, str, int], Use] = {}
        self.block_values: dict[int, _Known] = {}

    # ---- recording

    def _home(self, model: Model, name: str) -> tuple[str, str] | None:
        """The table and column that `name` on `model` stands for; a relation stands for its foreign key."""
        for _ in range(8):
            for column in (name, model.keys.get(name)):
                if column in model.columns:
                    return model.table, column
            if model.parent not in self.models:
                return None
            model = self.models[model.parent]
        return None

    def record(self, src: SourceFile, known: _Known, name: str, line: int, *, query: bool) -> None:
        model = self.models[known.model]
        home = self._home(model, name)
        if home is None or home not in self.wanted or name in known.aliases:
            return
        query = query and not known.loaded
        related = name in model.columns and (name in model.one or name in model.many)
        renamed = related and (home in self.dropped or not model.file.endswith(".py"))  # a relation took the column's name
        possible = known.guess or renamed or name in (model.stands_in if query else model.members)
        link = "name" if known.guess else "query" if query else "relation" if known.related else "object"
        text = src.lines[line - 1].strip()[:200] if line <= len(src.lines) else ""
        use = Use(*home, src.path, line, text, link, "possible" if possible else "used")
        order = ("query", "object", "relation", "name")
        old = self.uses.get((*home, src.path, line))
        if old is None or (use.certainty == "possible", order.index(link)) < (old.certainty == "possible", order.index(old.link)):
            self.uses[(*home, src.path, line)] = use

    # ---- what a value is

    def _model(self, src: SourceFile, written: str) -> str | None:
        """The model that a class name in this file means, or None: another library or file can have a class of the same name."""
        key = (src.path, written)
        if key not in self.resolved:
            self.resolved[key] = self._find_model(src, written)
        return self.resolved[key]

    def _find_model(self, src: SourceFile, written: str) -> str | None:
        name = last_name(written)
        if src.grammar == "ruby":
            path = written.removeprefix("::")
            if path == written == name in self.models and self.models[name].rivals and self._inside(src, self.models[name].rivals):
                return None
            return name if name in self.models and ("::" not in path or any(f"::{f}".endswith(f"::{path}") for f in self.models[name].full)) else None
        if src.grammar == "php":
            first, slash, rest = written.lstrip("\\").partition("\\")
            absolute = written.startswith("\\")
            path = written.lstrip("\\")
            if not absolute and first in src.imports:
                path, absolute = src.imports[first][0] + slash + rest, True
            name = last_name(path)
            if name not in self.models:
                return None
            full = self.models[name].full
            known = "\\" not in path or any("\\" not in f or f == path or not absolute and f.endswith(f"\\{path}") for f in full)
            return name if known else None
        if src.grammar != "python":
            return name if name in self.models else None
        qualifier = written.rpartition(".")[0]
        if qualifier:
            paths = [f"{whole}.{name}" for whole in src.imports.get(qualifier, [qualifier])]
        elif name in src.imports:
            paths = src.imports[name]
        else:
            model = self.models.get(name)
            return name if model is not None and src.path not in model.others else None
        return next((n for n in (last_name(p) for p in paths if self._module_has(p)) if n), None)

    def _inside(self, src: SourceFile, namespaces: set[str]) -> bool:
        """Whether a Ruby file opens one of the namespaces, in one line (`module Blog::Api`) or in several."""
        opened = re.findall(r"^[ \t]*(?:module|class)[ \t]+([\w:]+)", src.code.decode("utf-8", "replace"), re.M)
        return any(in_namespace("::".join(opened[i:]), namespaces) for i in range(len(opened)))

    def _in_module(self, src: SourceFile, e: Expr, scope: _Scope) -> str | None:
        """The model that `models.User` names in Python, where `models` is an imported module and not a variable."""
        if src.grammar != "python" or not e.text[:1].isupper():
            return None
        parts, base = [e.text], e.base
        while base is not None and base.kind == "attr":
            parts.append(base.text)
            base = base.base
        if base is None or base.kind != "name" or base.text in scope.vars:
            return None
        return self._model(src, ".".join([base.text, *reversed(parts)]))

    def _module_has(self, path: str) -> bool:
        """Whether `app.models.User` can be the model User: its module is in this repository, and holds or passes on the model
        and not another class of that name."""
        module, _, name = path.rpartition(".")
        model = self.models.get(name)
        if model is None:
            return False
        parts = module.strip(".").split(".")
        if parts == [""]:
            return True
        for inside in (parts, parts[1:]):  # an installed package's own name is often not a folder
            folder = f"/{'/'.join(inside)}/"
            found = [m for m in self.modules if folder in m] if inside else []
            if inside is parts and not module.startswith("."):  # `import stripe` is not `billing/stripe.py` when billing is a package
                found = [m for m in found if f"{m[:m.index(folder)]}/" not in self.modules]
            if found:
                if any(_module(f) in found for f in model.files):
                    return True
                return not any(_module(f) in found for f in model.others) and any({name, "*"} & self.modules[m].imports.keys() for m in found)
        return False

    def _follow(self, known: _Known, name: str) -> _Known | None:
        model = self.models[known.model]
        for relations, shape in ((model.one, "one"), (model.many, "many")):
            if relations.get(name) in self.models:
                return _Known(shape, relations[name], known.guess, True)
        return None

    def _guess(self, name: str) -> _Known | None:
        model = self.guesses.get(name.lstrip("@_"))
        return _Known("one", model, guess=True) if model else None

    def known(self, src: SourceFile, e: Expr, scope: _Scope) -> _Known | None:
        if e.kind == "name":
            return self._known_name(src, e.text, scope, e.full)
        if e.kind == "new":
            model = self._model(src, e.full)
            return _Known("one", model) if model else None
        if e.kind == "attr":
            return self._known_attr(src, e, scope)
        if e.kind == "call":
            return self._known_call(src, e, scope)
        if e.kind == "index" and src.grammar != "ruby":
            base = self.known(src, e.base, scope)
            if base is not None and base.shape == "many" and e.args[0].value.kind != "str":
                return replace(base, shape="one")
        return None

    def _known_name(self, src: SourceFile, name: str, scope: _Scope, full: str = "") -> _Known | None:
        if name in scope.vars:
            return scope.vars[name]
        if name in ("self", "this", "static") and scope.owner:
            one = name == "this" or (name == "self" and src.grammar != "php" and scope.instance)
            return _Known("one" if one else "class", scope.owner)
        if name[:1].isupper():
            model = self._model(src, full or name)
            return _Known("class", model) if model else None
        if src.grammar == "ruby" and scope.owner and not scope.instance and name in _MANY:  # `where.not(...)` in a scope
            return _Known("many", scope.owner)
        return scope.fields.get(name) or self._guess(name)

    def _known_attr(self, src: SourceFile, e: Expr, scope: _Scope) -> _Known | None:
        name = e.text.rstrip("?!")
        model = self._in_module(src, e, scope)
        if model:
            return _Known("class", model)
        if e.base.kind == "name" and e.base.text in ("self", "this"):
            field = scope.fields.get(name)
            if field is not None:
                return field
        base = self.known(src, e.base, scope)
        if base is None:
            return self._guess(name)
        if base.shape == "one":
            if name in _ITSELF:
                return base
            related = self._follow(base, name)
            return replace(related, loaded=True) if related is not None and related.shape == "many" and src.grammar == "php" else related
        if name in ("objects", "query", "_base_manager", "_default_manager") or name.endswith("_objects"):
            return replace(base, shape="many")
        return self._result(src, base, name, e.args)

    def _known_call(self, src: SourceFile, e: Expr, scope: _Scope) -> _Known | None:
        if e.base is None:
            if src.grammar == "python":
                if e.text[:1].isupper():
                    model = self._model(src, e.text)
                    return _Known("one", model) if model else None
                if e.text in ("get_object_or_404", "aget_object_or_404", "select") and e.args:
                    target = self.known(src, e.args[0].value, scope)
                    return replace(target, shape="many" if e.text == "select" else "one") if target and target.shape != "one" else None
            if src.grammar == "ruby" and scope.owner and not scope.instance:
                return self._result(src, _Known("class", scope.owner), e.text, e.args)
            return None
        model = self._in_module(src, e, scope)
        if model:
            return _Known("one", model)
        if e.text == "query" and src.grammar == "python" and e.args:  # session.query(User)
            target = self.known(src, e.args[0].value, scope)
            return replace(target, shape="many") if target is not None and target.shape == "class" else None
        base = self.known(src, e.base, scope)
        if base is None:
            return None if e.args else self._guess(e.text)
        if base.shape == "one":
            if e.text in _ITSELF:
                return base
            related = self._follow(base, e.text)
            return replace(related, shape="many") if related is not None and src.grammar == "php" else related
        return self._result(src, base, e.text, e.args)

    @staticmethod
    def _result(src: SourceFile, base: _Known, name: str, args: list[Arg]) -> _Known | None:
        named = {a.key for a in args if a.key} if src.grammar == "python" and name in _ALIASES else set()
        if src.grammar != "python" and _SELECTS.search(name):
            named = {w for a in args for w in re.findall(r"\bas\s+[\"`']?(\w+)", src.text(a.node), re.I)}
        many = replace(base, shape="many", aliases=base.aliases | named)
        if src.grammar == "php" and name in ("get", "all"):
            return replace(many, loaded=True)
        if src.grammar == "php" and _SELECTS.search(name):
            return many
        if src.grammar == "ruby" and args and (name in ("first", "last", "take") or name == "find" and args[0].value.kind == "list"):
            return many
        if name in _ONE:
            return replace(base, shape="one", loaded=False)
        return many if name in _MANY else None

    # ---- columns named in a query

    def _lookup(self, src: SourceFile, base: _Known, text: str, line: int) -> None:
        text = text.strip()
        eager = re.fullmatch(r"([\w.]+):([\w,]+)", text) if src.grammar == "php" else None
        if eager:  # with('posts:id,title')
            current: _Known | None = base
            for part in eager.group(1).split("."):
                self.record(src, current, part, line, query=True)
                current = self._follow(current, part)
                if current is None:
                    return
            for column in eager.group(2).split(","):
                self.record(src, current, column, line, query=True)
            return
        if src.grammar == "python":
            current = base
            for part in text.lstrip("-+").split("__"):
                self.record(src, current, part, line, query=True)
                current = self._follow(current, part) or self._follow(current, f"{part}_set")
                if current is None:
                    return
        elif re.fullmatch(r"\w+", text):
            self.record(src, base, text, line, query=True)
        else:
            self._fragment(src, base, text, line)

    def _bare(self, base: _Known, queries: Sequence[Subquery], at: int, column: str) -> _Known | None:
        """The model that a bare column name at this place in a piece of SQL belongs to: an inner query's own tables come first."""
        for query in reversed([q for q in queries if q.start < at < q.end]):  # the innermost starts last
            if not query.tables or any(t not in self.by_table for t in query.tables):
                return None  # a table we do not know may have the column
            owners = {self.by_table[t] for t in query.tables if column in self.models[self.by_table[t]].columns}
            if owners:
                return _Known("class", owners.pop()) if len(owners) == 1 else None
        return base

    def _fragment(self, src: SourceFile, base: _Known | None, text: str, line: int) -> None:
        """The columns in a piece of SQL: `users.nick`, and bare names when the query's own model is known."""
        sql = re.sub(r"'[^']*'|\bas\s+\w+", "''", text, flags=re.I).replace('"', "").replace("`", "")
        queries = subqueries(sql) if base is not None else ()
        for m in re.finditer(r"(?<![\w.:$'])(?:(\w+)\.)?(\w+)(?![\w.(])", sql):
            table, column = m.groups()
            if table is None:
                known = self._bare(base, queries, m.start(), column) if base is not None else None
                if known is not None:
                    self.record(src, known, column, line, query=True)
            elif table in self.by_table:
                self.record(src, _Known("class", self.by_table[table]), column, line, query=True)

    def _option(self, src: SourceFile, base: _Known, arg: Arg) -> None:
        """`nick=x`, `nick: x`, `'nick' => x`, and `users: {nick: x}` for a joined table."""
        line = arg.node.start_point[0] + 1
        if arg.value.kind == "map":
            joined = self._follow(base, arg.key) or (_Known("class", self.by_table[arg.key]) if arg.key in self.by_table else None)
            if joined is not None and arg.key not in self.models[base.model].columns:
                for inner in arg.value.args:
                    if inner.key:
                        self._option(src, joined, inner)
                return
        self._lookup(src, base, arg.key, line)

    def _asked(self, src: SourceFile, base: _Known, name: str, args: list[Arg]) -> None:
        position = 0
        first = args[0].value if args else None
        filled = set(re.findall(r"(?<!:):(\w+)", first.text)) if first is not None and first.kind == "str" else set()  # `id = :nick`
        for arg in args:
            value = arg.value
            if arg.key is not None:
                if arg.key in filled:
                    continue
                if arg.key in ("defaults", "create_defaults") and value.kind == "map":
                    for inner in value.args:
                        if inner.key:
                            self._option(src, base, inner)
                elif name not in _ALIASES and name not in _ASKS_IN_CLASS:
                    self._option(src, base, arg)
                continue
            position += 1
            if position > 1 and name not in _ALL_ARGUMENTS and value.kind != "map":
                continue
            if value.kind == "str" and not (src.grammar == "python" and name in ("get", "filter", "where", "options")):
                self._lookup(src, base, value.text, value.node.start_point[0] + 1)
            elif value.kind == "list":
                for index, inner in enumerate(value.args):
                    if inner.value.kind == "str" and (index == 0 or re.fullmatch(r"\w+", inner.value.text)):
                        self._lookup(src, base, inner.value.text, inner.node.start_point[0] + 1)
            elif value.kind == "map":
                for inner in value.args:
                    if inner.key and inner.key not in filled:
                        self._option(src, base, inner)

    def _call(self, src: SourceFile, node: Node, e: Expr, scope: _Scope) -> None:
        if e.base is None:
            if src.grammar == "python":
                if e.text[:1].isupper():
                    if self._model(src, e.text):
                        self._asked(src, _Known("class", self._model(src, e.text)), "new", e.args)
                elif e.text in ("get_object_or_404", "aget_object_or_404") and e.args:
                    target = self.known(src, e.args[0].value, scope)
                    if target is not None:
                        self._asked(src, target, "get", e.args[1:])
            elif src.grammar == "ruby" and scope.owner and (e.text in _ASKS or e.text in _ASKS_IN_CLASS):
                self._asked(src, _Known("one" if scope.instance else "class", scope.owner), e.text, e.args)
            base = self.known(src, e, scope)
        elif self._in_module(src, e, scope):  # models.User(nick=1)
            base = _Known("one", self._in_module(src, e, scope))
            self._asked(src, replace(base, shape="class"), "new", e.args)
        else:
            base = self.known(src, e.base, scope)
            if base is not None and e.text in _ASKS:
                self._asked(src, base, e.text, e.args)
                if src.grammar == "python" and base.shape != "one":
                    self._django_expressions(src, base, node)
            elif base is None and _ALWAYS_A_QUERY.fullmatch(e.text) and src.grammar != "python":
                for arg in e.args:
                    if arg.value.kind == "str" and re.search(r"\w\.\w", arg.value.text):
                        self._fragment(src, None, arg.value.text, arg.node.start_point[0] + 1)
            if base is not None:
                for arg in e.args:
                    if arg.key in ("update_fields", "fields") and arg.value.kind == "list":
                        for inner in arg.value.args:
                            self.record(src, base, inner.value.text, inner.node.start_point[0] + 1, query=True)
        if base is not None and base.shape != "one":
            self._bind_blocks(src, node, e, base)

    def _django_expressions(self, src: SourceFile, base: _Known, node: Node) -> None:
        arguments = node.child_by_field_name("arguments")
        for inner in _walk(arguments) if arguments is not None else ():
            if inner.type == "call" and last_name(src.text(inner.child_by_field_name("function"))) in _DJANGO_EXPRESSIONS:
                self._asked(src, base, "_expression", expr(src, inner).args)

    def _bind_blocks(self, src: SourceFile, node: Node, e: Expr, base: _Known) -> None:
        """Say what the parameter of a block or closure given to this call is."""
        one = replace(base, shape="one")
        if src.grammar == "ruby":
            block = node.child_by_field_name("block")
            if block is not None:
                self.block_values[block.id] = replace(base, shape="many") if e.text in ("find_in_batches", "in_batches") else one
        elif src.grammar == "php":
            query = re.match(r"(or)?[wW]here|when|with|chunk", e.text)
            for arg in e.args:
                closure = arg.node.named_children[-1] if arg.node.named_children else None
                if closure is not None and closure.type in ("anonymous_function", "arrow_function"):
                    self.block_values[closure.id] = replace(base, shape="many") if query else one

    # ---- walking a file

    def file(self, src: SourceFile) -> None:
        self.block_values = {}
        if src.language in ("html", "blade"):
            self._template(src)
        else:
            self.visit(src, src.root, _Scope({}, None, False, _Fields()))

    def visit(self, src: SourceFile, node: Node, scope: _Scope) -> None:
        kind, get = node.type, node.child_by_field_name
        if kind in _WHOLE and not self.named.search(src.code, node.start_byte, node.end_byte):
            return  # nothing in it names a column, and what it assigns is not seen outside it
        if kind in ("class_definition", "class", "module", "class_declaration", "trait_declaration") and get("name") is not None:
            name = last_name(src.text(get("name")))
            model = self.models.get(name)
            scope = _Scope({}, name if model is not None and model.file == src.path else None, False, _Fields())
            bare = scope.copy()
            scope.fields = _Fields(lambda: self._class_fields(src, node, bare))
        elif kind in _FUNCTIONS and not (kind == "block" and src.grammar != "ruby"):
            self._function(src, node, scope)
            return
        elif kind in ("list_comprehension", "generator_expression", "set_comprehension", "dictionary_comprehension"):
            scope = scope.copy()
            for child in node.named_children:
                if child.type == "for_in_clause":
                    self._loop(src, child.child_by_field_name("left"), child.child_by_field_name("right"), scope)
        elif kind == "for_statement" and src.grammar == "python":
            self._loop(src, get("left"), get("right"), scope)
        elif kind == "foreach_statement" and len(node.named_children) > 1:
            target = node.named_children[1]
            self._loop(src, target.named_children[-1] if target.type == "pair" else target, node.named_children[0], scope)
        elif kind == "for":  # Ruby
            self._set(src, get("pattern"), scope)
        elif kind in ("exception_variable", "in_clause", "as_pattern_target"):
            self._set(src, get("pattern") or node, scope)
        elif kind == "catch_clause" and get("name") is not None:
            self._set(src, get("name"), scope)
        elif kind == "operator_assignment" and get("left").type == "identifier" or kind == "named_expression":
            left, right = get("left") or get("name"), get("right") or get("value")
            self.visit(src, right, scope)
            scope.vars[src.text(left)] = self.known(src, expr(src, right), scope) or self._guess(src.text(left))
            return
        elif kind in ("assignment", "assignment_expression"):
            self._assignment(src, node, scope)
            return
        elif kind in _ATTRIBUTES or kind == "call" and src.grammar == "ruby":
            self._attribute(src, node, scope)
        elif kind in ("element_reference", "subscript_expression", "subscript"):
            e = expr(src, node)
            if e.kind == "index" and e.args[0].value.kind == "str":
                base = self.known(src, e.base, scope)
                if base is not None and base.shape == "one" and not base.guess:  # a hash is often named like a model
                    self.record(src, base, e.args[0].value.text, node.start_point[0] + 1, query=False)
        elif kind in ("string", "encapsed_string"):
            self._qualified(src, node)
        elif kind == "identifier" and src.grammar == "ruby" and scope.owner and scope.instance:
            self._bare_name(src, node, scope)
        if kind in _CALLS:
            e = expr(src, node)
            if e.kind in ("call", "attr"):
                self._call(src, node, e, scope)
        for child in node.named_children:
            self.visit(src, child, scope)

    def _set(self, src: SourceFile, pattern: Node, scope: _Scope) -> None:
        """The variables in `pattern` now hold something else."""
        for item in _walk(pattern):
            named = item.type == "keyword_pattern" and item.child_by_field_name("value") is None  # `in {nick:}`
            if named or item.type in ("identifier", "variable_name"):
                word = src.text(item.named_children[0] if named else item).strip("$:")
                scope.vars[word] = self._guess(word)

    def _qualified(self, src: SourceFile, node: Node) -> None:
        """`'users.nick'` given to a call that takes columns; on its own it is only possible, and in any other call it is
        something else (a translation, a setting)."""
        m = _QUALIFIED.fullmatch(expr(src, node).text)
        if m is None or m.group(1) not in self.by_table:
            return
        call = node.parent
        while call is not None and call.type not in _CALLS and call.type not in _FUNCTIONS:
            call = call.parent
        name = expr(src, call).text if call is not None and call.type in _CALLS else None
        name = name.split(".")[-1] if name else name
        if name is None or name in _ASKS or _TAKES_COLUMNS.search(name):
            self.record(src, _Known("class", self.by_table[m.group(1)], guess=name is None), m.group(2), node.start_point[0] + 1, query=True)

    def _attribute(self, src: SourceFile, node: Node, scope: _Scope) -> None:
        e = expr(src, node)
        parent = node.parent
        if e.kind != "attr" or src.grammar == "python" and parent is not None and parent.type == "call" and parent.child_by_field_name("function") == node:
            return
        base = self.known(src, e.base, scope)
        if base is None or e.node is None:
            return
        if base.shape == "one":
            self.record(src, base, e.text.rstrip("?!"), e.node.start_point[0] + 1, query=False)
        elif base.shape == "class" and src.grammar == "python":  # User.nick, SQLAlchemy's way to name a column
            self.record(src, base, e.text, e.node.start_point[0] + 1, query=True)

    def _bare_name(self, src: SourceFile, node: Node, scope: _Scope) -> None:
        """`nick` alone in a Rails model's method is `self.nick`, unless it is a variable."""
        name, parent = src.text(node), node.parent
        if name not in scope.vars and node not in (parent.child_by_field_name("method"), parent.child_by_field_name("name")):
            self.record(src, _Known("one", scope.owner), name, node.start_point[0] + 1, query=False)

    def _function(self, src: SourceFile, node: Node, scope: _Scope) -> None:
        kind, scope = node.type, scope.copy()
        if kind in ("method", "method_declaration", "function_definition", "singleton_method"):
            scope.instance = kind != "singleton_method"
            if src.grammar == "python":
                parameters = src.text(node.child_by_field_name("parameters"))
                scope.instance = bool(re.match(r"\(\s*self\b", parameters)) or scope.instance and "self" in scope.vars
        elif src.grammar == "ruby" and scope.owner and not scope.instance:
            scope.instance = self._on_the_object(src, node)
        self._parameters(src, node, scope)
        for child in node.named_children:
            if child.type not in ("parameters", "method_parameters", "block_parameters", "lambda_parameters", "formal_parameters"):
                self.visit(src, child, scope)

    @staticmethod
    def _on_the_object(src: SourceFile, node: Node) -> bool:
        """Whether a block or lambda in a class body runs on an object: a callback's block, or an `if:` or `unless:` condition."""
        parent = node.parent
        if parent.type == "pair":
            return src.text(parent.child_by_field_name("key")).strip(":") in ("if", "unless")
        while parent is not None and parent.type in ("argument_list", "lambda"):
            parent = parent.parent
        return parent is not None and parent.type == "call" and bool(_ON_THE_OBJECT.fullmatch(src.text(parent.child_by_field_name("method"))))

    def _parameters(self, src: SourceFile, node: Node, scope: _Scope) -> None:
        parameters = node.child_by_field_name("parameters")
        value = self.block_values.get(node.id)
        for index, item in enumerate(parameters.named_children if parameters is not None else ()):
            if item.type == "destructured_parameter":
                self._set(src, item, scope)
                continue
            name = item.child_by_field_name("name")
            if name is None:
                name = item if item.type == "identifier" else next(
                    (c for c in item.named_children if c.type in ("identifier", "variable_name")), None)
            if name is None:
                continue
            word, annotation = src.text(name).lstrip("$"), item.child_by_field_name("type")
            if word in ("self", "cls") and src.grammar == "python":
                if word == "cls" and scope.owner:
                    scope.vars["cls"] = _Known("class", scope.owner)
            elif annotation is not None and self._annotated(src, annotation) is not None:
                scope.vars[word] = self._annotated(src, annotation)
            elif value is not None and index == 0:
                scope.vars[word] = value
            else:
                scope.vars[word] = self._guess(word) if annotation is None else None

    def _annotated(self, src: SourceFile, node: Node) -> _Known | None:
        text = re.sub(r"[\"'?\s]", "", src.text(node))
        text = re.sub(r"\|?\b(None|null)\b\|?", "", text)
        text = re.sub(r"^(?:\w+\.)?Optional\[(.*)\]$", r"\1", text)
        many = re.fullmatch(r"(?:\w+\.)*(?:QuerySet|list|List|Collection|Iterable|Sequence|Builder)\[([\w.]+)[^\]]*\]", text)
        written = many.group(1) if many else text.split("[")[0]
        model = self._model(src, written) if re.fullmatch(r"[\w.\\]+", written) else None
        return _Known("many" if many else "one", model) if model else None

    def _loop(self, src: SourceFile, left: Node | None, right: Node | None, scope: _Scope) -> None:
        if left is None or right is None:
            return
        target, value = expr(src, left), self.known(src, expr(src, right), scope)
        if target.kind == "name":
            scope.vars[target.text] = replace(value, shape="one") if value is not None and value.shape == "many" else self._guess(target.text)
        elif target.kind == "list" or left.type == "pattern_list":
            self._set(src, left, scope)
            counted = expr(src, right)
            if counted.kind == "call" and counted.text == "enumerate" and counted.args and len(left.named_children) == 2:
                self._loop(src, left.named_children[1], counted.args[0].node, scope)

    def _assignment(self, src: SourceFile, node: Node, scope: _Scope) -> None:
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        if left is None:
            return
        target = expr(src, left)
        plain = target.kind == "name" and left.type in ("identifier", "variable_name", "instance_variable")
        if right is not None:
            self.visit(src, right, scope)
        if left.type in ("left_assignment_list", "pattern_list", "tuple_pattern", "list_literal"):
            for item in left.named_children:
                if item.type in ("identifier", "variable_name"):
                    self._set(src, item, scope)
        if not plain:
            self.visit(src, left, scope)
        if plain:
            annotation = node.child_by_field_name("type")
            value = self._annotated(src, annotation) if annotation is not None else None
            if value is None and right is not None:
                value = self.known(src, expr(src, right), scope)
            if value is None and (right is None or right.type not in _LITERALS):
                value = self._guess(target.text)
            scope.vars[target.text] = value

    def _class_fields(self, src: SourceFile, node: Node, scope: _Scope) -> dict[str, _Known]:
        """What `self.x`, `@x` and `$this->x` hold, when every assignment in the class agrees."""
        fields: dict[str, _Known] = {}
        typed: dict[str, _Known] = {}
        unclear: set[str] = set()
        for item in _walk(node):
            name = value = None
            if item.type in ("assignment", "assignment_expression"):
                left, right = item.child_by_field_name("left"), item.child_by_field_name("right")
                target = expr(src, left)
                if target.kind == "attr" and target.base.kind == "name" and target.base.text in ("self", "this"):
                    name = target.text
                elif left is not None and left.type == "instance_variable":
                    name = src.text(left)
                if name is None or right is None or right.type in ("nil", "none", "null"):
                    continue
                value = self.known(src, expr(src, right), scope)
            elif item.type in ("property_promotion_parameter", "property_declaration"):
                annotation, found = item.child_by_field_name("type"), re.search(r"\$(\w+)", src.text(item))
                if annotation is None or found is None:
                    continue
                value = self._annotated(src, annotation)
                if value is not None:
                    typed[found.group(1)] = value
                continue
            else:
                continue
            if value is None or value.guess or name in fields and fields[name] != value:
                unclear.add(name)
            else:
                fields[name] = value
        return {name: value for name, value in fields.items() if name not in unclear} | typed

    # ---- templates, where only names say what a value is

    _OUTPUT = re.compile(r"\{\{(?:(?!\{\{).)*?\}\}|\{!!(?:(?!\{!!).)*?!!\}|@(?:if|elseif|foreach|include|unless|php|can|isset|forelse)\b[^\n]*|\{%(?:(?!\{%).)*?%\}"
                         r"|<\?(?:php|=)(?:(?!<\?).)*?\?>|:[\w-]+=\"[^\"]*\"", re.S)
    _BLADE = re.compile(r"\$(\w+)((?:\??->\w+(?!\w*\())+)")
    _DOTTED = re.compile(r"(?<![\w.'\"/-])([a-z]\w*)((?:\.\w+)+)")

    def _template(self, src: SourceFile) -> None:
        text = src.source.decode("utf-8", "replace")
        starts = [0, *(m.end() for m in re.finditer("\n", text))]
        for block in self._OUTPUT.finditer(text):
            for m in (self._BLADE if src.language == "blade" else self._DOTTED).finditer(block.group(0)):
                known = self._guess(m.group(1))
                for part in re.finditer(r"\w+", m.group(2)):
                    if known is None:
                        known = self._guess(part.group(0))
                        continue
                    at = block.start() + m.start(2) + part.start()
                    if known.shape == "one":
                        self.record(src, known, part.group(0), bisect_right(starts, at), query=False)
                    known = self._follow(known, part.group(0))


def _module(path: str) -> str:
    """`app/models/__init__.py` as `/app/models/`, to look module names up in."""
    return f"/{path.removesuffix('.py').removesuffix('/__init__')}/"


def link_columns(files: Sequence[SourceFile], models: dict[str, Model], wanted: set[tuple[str, str]],
                 skipped: list[str] | None = None, dropped: dict[tuple[str, str], str | None] | None = None) -> list[Use]:
    """Every use of the `wanted` (table, column) pairs, by file and line, one row per line. Files too deeply nested to follow are
    added to `skipped`. `dropped` holds the columns that are gone, with the relation each was the key of, which its model no longer has."""
    for model in models.values():
        for (table, column), relation in (dropped or {}).items():
            if relation and model.table == table and relation not in model.one and relation not in model.many:
                model.keys[relation] = column
    words = {w for _, column in wanted for w in (column, column.removesuffix("_id")) if w}
    words |= {name for model in models.values() for name, key in model.keys.items() if (model.table, key) in wanted}
    if not words:
        return []
    named = re.compile(rf"(?<![A-Za-z0-9])(?:{'|'.join(re.escape(w) for w in sorted(words))})(?![A-Za-z0-9])".encode())  # `_` ends a word: owner__nick
    linker = _Linker(models, wanted, named, {_module(f.path): f for f in files if f.language == "python"}, dropped)
    for src in files:
        if named.search(src.source):
            try:
                linker.file(src)
            except RecursionError:
                if skipped is not None:
                    skipped.append(src.path)
    return sorted(linker.uses.values(), key=lambda u: (u.file, u.line, u.table, u.column))
