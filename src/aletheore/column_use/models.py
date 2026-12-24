"""Which class stands for which database table, in Django, SQLAlchemy, Rails and Laravel code."""

from __future__ import annotations

import os
import re
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from tree_sitter import Node

from aletheore.column_use.syntax import SourceFile, expr, last_name
from aletheore.scanner.detect import _iter_pruned_tree

_LANGUAGES = {".py": "python", ".rb": "ruby", ".rake": "ruby", ".jbuilder": "ruby", ".erb": "erb", ".php": "php",
              ".html": "html", ".jinja": "html", ".jinja2": "html", ".j2": "html"}
_UNREAD_TEMPLATES = (".haml", ".slim", ".twig")
READ_SUFFIXES = tuple(_LANGUAGES)
_LEFT_OUT = re.compile(
    r"(^|/)(\w*migrations?|migrate|versions|vendor|tests?|spec|e2e|testing|seeders|seeds|factories|static|public|docs?|locales?|lang)/"
    r"|(^|/)(test_[^/]*|conftest\.py|seeds\.rb|schema\.rb)$|_(test|spec)\.\w+$|Test\.php$")
_MAX_BYTES = 800_000

# What a model finally inherits from. A class only counts once a table of its name exists, so a loose list does no harm.
_ROOTS = {"Model", "ApplicationRecord", "Base", "DeclarativeBase", "SqlAlchemyBase", "SQLModel", "Authenticatable", "Pivot", "MorphPivot",
          "AbstractUser", "AbstractBaseUser"}
_CLASS = {
    "python": re.compile(r"^[ \t]*class\s+(\w+)\s*(?:\(([^)]*)\))?\s*:", re.M),
    "ruby": re.compile(r"^[ \t]*(?:class|module)\s+([\w:]+)(?:\s*<\s*([\w:]+))?", re.M),
    "php": re.compile(r"^[ \t]*(?:(?:abstract|final|readonly)\s+)*(?:class|trait)\s+(\w+)(?:\s+extends\s+([\w\\]+))?", re.M),
}
_NAMES_A_TABLE = re.compile(rb"db_table|__tablename__|self\.table_name|\$table\b")
_IRREGULAR = {"person": "people", "child": "children", "datum": "data", "man": "men", "woman": "women", "medium": "media"}


@dataclass
class Model:
    """`one` and `many` map a relation's name to a model's name. `members` are names the class itself answers to (methods,
    properties, accessors), its parents and mixins included, so `object.name` may not be the column; `stands_in` are the ones that
    answer in a query too. `keys` maps a relation to the column that holds its key, when that column is on this table. `parent` is
    the nearest parent model on another table: the child has that table's columns too. `files` and `full` are where the class is
    written and its names with their namespace; `others` are other files with a class of this name. `rivals` are the Ruby namespaces
    where the name means another model."""

    name: str
    file: str
    table: str
    columns: set[str]
    one: dict[str, str] = field(default_factory=dict)
    many: dict[str, str] = field(default_factory=dict)
    members: set[str] = field(default_factory=set)
    stands_in: set[str] = field(default_factory=set)
    keys: dict[str, str] = field(default_factory=dict)
    parent: str | None = None
    files: set[str] = field(default_factory=set)
    full: set[str] = field(default_factory=set)
    others: set[str] = field(default_factory=set)
    rivals: set[str] = field(default_factory=set)


@dataclass
class _Class:
    name: str
    full_name: str
    src: SourceFile
    bases: list[str]
    table: str | None = None  # as written in the class
    abstract: bool = False
    one: dict[str, str] = field(default_factory=dict)
    many: dict[str, str] = field(default_factory=dict)
    members: set[str] = field(default_factory=set)
    stands_in: set[str] = field(default_factory=set)
    keys: dict[str, str] = field(default_factory=dict)
    reverse: list[tuple[str, str, bool]] = field(default_factory=list)  # target model, name on it, whether it is one row
    paths: dict[str, str] = field(default_factory=dict)  # Rails: the class a relation names, with its namespace


def code_files(repo: Path) -> tuple[list[SourceFile], list[str]]:
    """Code and templates in path order, without migrations, tests, seeds and vendored code; and the files that could not be read."""
    files, unread = [], []
    for path, is_dir in _iter_pruned_tree(repo):
        if is_dir:
            continue
        suffix = os.path.splitext(path.name)[1]
        language = "blade" if path.name.endswith(".blade.php") else _LANGUAGES.get(suffix)
        if language is None and suffix not in _UNREAD_TEMPLATES:
            continue
        rel = path.relative_to(repo).as_posix()
        if _LEFT_OUT.search(rel) or path.is_symlink():
            continue
        if language is None:
            unread.append(rel)
            continue
        try:
            source = path.read_bytes()
        except OSError:
            unread.append(rel)
            continue
        if len(source) > _MAX_BYTES:
            unread.append(rel)
        else:
            files.append(SourceFile(rel, language, source))
    return sorted(files, key=lambda f: f.path), sorted(unread)


def snake(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name).lower()


def _plurals(word: str) -> list[str]:
    """Every likely plural of a snake_case name; the caller keeps the one that is a table."""
    head, _, last = word.rpartition("_")
    forms = [_IRREGULAR.get(last), last[:-1] + "ies" if last.endswith("y") else None, last + "s", last + "es", last]
    return [f"{head}_{form}" if head else form for form in forms if form]


def _singular(word: str) -> str:
    for one, many in _IRREGULAR.items():
        if word == many or word.endswith("_" + many):
            return word[: -len(many)] + one
    if word.endswith("ies"):
        return word[:-3] + "y"
    if re.search(r"(ch|sh|x|ss|us)es$", word):
        return word[:-2]
    return word.removesuffix("s")


def _camel(word: str) -> str:
    return "".join(part.capitalize() for part in word.split("_"))


def _class_nodes(node: Node, names: tuple[str, ...], src: SourceFile, outer: str = "") -> Iterator[tuple[Node, str]]:
    for child in node.named_children:
        if child.type in names and child.child_by_field_name("name") is not None:
            full = f"{outer}::{src.text(child.child_by_field_name('name'))}".strip(":")
            yield child, full
            yield from _class_nodes(child, names, src, full if src.grammar == "ruby" else "")
        elif child.type not in ("function_definition", "method", "singleton_method", "method_declaration", "expression_statement"):
            yield from _class_nodes(child, names, src, outer)


_CLASS_NODES = {"python": ("class_definition",), "ruby": ("class", "module"), "php": ("class_declaration", "trait_declaration")}


def _read_classes(src: SourceFile) -> list[_Class]:
    read = {"python": _python_class, "ruby": _ruby_class, "php": _php_class}[src.grammar]
    out = []
    for node, full in _class_nodes(src.root, _CLASS_NODES[src.grammar], src):
        cls = _Class(last_name(full), full, src, [])
        read(cls, src, node)
        out.append(cls)
    return out


def _body(node: Node) -> list[Node]:
    body = node.child_by_field_name("body")
    return body.named_children if body is not None else []


def _python_class(cls: _Class, src: SourceFile, node: Node) -> None:
    text = src.text
    supers = node.child_by_field_name("superclasses")
    cls.bases = [last_name(text(c)) for c in (supers.named_children if supers is not None else ()) if c.type != "keyword_argument"]
    assigned: dict[str, tuple[Node | None, str]] = {}
    for item in _body(node):
        if item.type == "expression_statement" and item.named_children:
            item = item.named_children[0]
        in_queries = False
        if item.type == "decorated_definition":
            in_queries = any(c.type == "decorator" and "hybrid" in text(c) for c in item.named_children)
            item = item.child_by_field_name("definition")
        if item.type == "function_definition":
            name = text(item.child_by_field_name("name"))
            cls.members.add(name)
            if in_queries:
                cls.stands_in.add(name)
        elif item.type == "class_definition" and text(item.child_by_field_name("name")) == "Meta":
            meta = text(item)
            named = re.search(r"\bdb_table\s*=\s*[\"']([\w.]+)", meta)
            cls.table = named.group(1) if named else cls.table
            cls.abstract = bool(re.search(r"\babstract\s*=\s*True", meta))
        elif item.type == "assignment":
            assigned[text(item.child_by_field_name("left"))] = (item.child_by_field_name("right"), text(item.child_by_field_name("type")))
    if "__tablename__" in assigned:
        cls.table = expr(src, assigned["__tablename__"][0]).text or None
    for name, (right, annotation) in assigned.items():
        value = expr(src, right)
        made_by = value.text.split(".")[-1] if value.kind == "call" else ""
        if made_by in _PYTHON_STAND_INS and "Column(" not in text(right) or right is not None and right.type in _PLAIN and not annotation:
            cls.members.add(name)
            if made_by in _PYTHON_STAND_INS[2:]:
                cls.stands_in.add(name)
        if made_by not in _PYTHON_RELATIONS:
            continue
        kind = value.text.split(".")[-1]
        options = {a.key: a.value for a in value.args if a.key}
        first = options.get("to") or next((a.value for a in value.args if a.key is None), None)
        target = last_name(first.text) if first is not None and first.kind in ("name", "attr", "str") else ""
        if target in ("self", "") and kind != "relationship":
            target = cls.name if target == "self" else ""
        if kind == "relationship":
            hinted = re.search(r"([A-Z]\w+)[\"'\]\s|]*(?:None)?\]*$", annotation.replace("Mapped", ""))
            target = target or (hinted.group(1) if hinted else "")
            if annotation:
                single = not re.search(r"\b(list|List|set|Set|Sequence|DynamicMapped|WriteOnlyMapped)\b", annotation)
            else:
                single = f"{name}_id" in assigned
            backref = options.get("backref")
            if backref is not None and target:
                back = backref.text if backref.kind == "str" else next((a.value.text for a in backref.args if a.key is None), "")
                if back:
                    alone = any(a.key == "uselist" and src.text(a.node).endswith("False") for a in backref.args)
                    cls.reverse.append((target, back, alone or not single))
        else:
            single = kind != "ManyToManyField"
            if target:
                back = options["related_name"].text if "related_name" in options else ""
                if not back.endswith("+"):
                    alone = kind == "OneToOneField"
                    cls.reverse.append((target, back or (cls.name.lower() if alone else cls.name.lower() + "_set"), alone))
        if target:
            (cls.one if single else cls.many)[name] = target
            if kind == "relationship":
                given = options.get("foreign_keys")
                given = given.args[0].value if given is not None and given.kind == "list" and len(given.args) == 1 else given
                key = last_name(given.text.strip("[]")) if given is not None and given.kind in ("name", "attr", "str") else f"{name}_id"
                if key in assigned:
                    cls.keys[name] = key
            elif single:
                cls.keys[name] = f"{name}_id"


# Class attributes that are not columns; from the third on, a query reaches them too.
_PYTHON_STAND_INS = ("property", "cached_property", "hybrid_property", "association_proxy", "synonym", "column_property")
_PLAIN = {"string", "integer", "float", "true", "false", "none", "list", "dictionary", "tuple", "set"}
_PYTHON_RELATIONS = {"ForeignKey", "OneToOneField", "ManyToManyField", "TreeForeignKey", "relationship"}


def _ruby_class(cls: _Class, src: SourceFile, node: Node) -> None:
    parent = node.child_by_field_name("superclass")
    if parent is not None and parent.named_children:
        cls.bases.append(last_name(src.text(parent.named_children[0])))
    _ruby_statements(cls, src, _body(node))


def _ruby_statements(cls: _Class, src: SourceFile, statements: list[Node]) -> None:
    for item in statements:
        if item.type == "method":
            cls.members.add(src.text(item.child_by_field_name("name")).rstrip("=?!"))
        elif item.type == "assignment" and src.text(item.child_by_field_name("left")) == "self.table_name":
            cls.table = expr(src, item.child_by_field_name("right")).text or None
        elif item.type == "call" and item.child_by_field_name("receiver") is None:
            call = expr(src, item)
            names = [a.value.text for a in call.args if a.key is None and a.value.kind == "str"]
            options = {a.key: a.value for a in call.args if a.key}
            if call.text == "included":
                block = item.child_by_field_name("block")
                _ruby_statements(cls, src, _body(block) if block is not None else [])
            elif call.text in ("include", "prepend"):
                cls.bases += [a.value.text for a in call.args if a.value.kind == "name"]
            elif call.text in ("attr_accessor", "attr_reader", "delegate", "has_one_attached", "has_many_attached", "attribute",
                               "alias_attribute", "alias_method", "define_method", "has_secure_password", "has_rich_text"):
                cls.members.update(names[:1] if call.text.startswith("alias") else names)
                if call.text == "alias_attribute":
                    cls.stands_in.update(names[:1])
            elif call.text in ("store_accessor", "store"):
                cls.members.update(names[1:])
            elif call.text == "monetize":
                cls.members.update(re.sub(r"_(cents|minor_units)$", "", n) for n in names)
            elif call.text in ("belongs_to", "has_one", "has_many", "has_and_belongs_to_many") and names:
                single = call.text in ("belongs_to", "has_one")
                if "polymorphic" not in options:
                    given = options.get("class_name")
                    if given is not None and "::" in given.text:
                        cls.paths[names[0]] = given.text
                    (cls.one if single else cls.many)[names[0]] = (
                        last_name(given.text) if given is not None and given.text else _camel(names[0] if single else _singular(names[0])))
                    if call.text == "belongs_to":
                        key = options.get("foreign_key")
                        cls.keys[names[0]] = key.text if key is not None and key.kind == "str" else f"{names[0]}_id"


_PHP_ONE = {"belongsTo", "hasOne", "hasOneThrough", "morphOne"}
_PHP_RELATION = re.compile(
    r"\$this\s*->\s*(belongsTo|hasOneThrough|hasOne|hasManyThrough|hasMany|belongsToMany|morphMany|morphOne|morphToMany|morphedByMany)"
    r"\(\s*([\w\\]+)::class(?:\s*,\s*['\"](\w+)['\"])?")


def _php_class(cls: _Class, src: SourceFile, node: Node) -> None:
    for child in node.named_children:
        if child.type == "base_clause":
            cls.bases += [last_name(src.text(c)) for c in child.named_children]
    for item in _body(node):
        text = src.text(item)
        if item.type == "use_declaration":
            cls.bases += [last_name(src.text(c)) for c in item.named_children if c.type in ("name", "qualified_name")]
        elif item.type == "property_declaration":
            named = re.search(r"\$table\s*=\s*['\"](\w+)", text)
            cls.table = named.group(1) if named else cls.table
        elif item.type == "method_declaration":
            name = src.text(item.child_by_field_name("name"))
            accessor = re.fullmatch(r"get(\w+)Attribute", name)
            if accessor:
                cls.members.add(snake(accessor.group(1)))
            elif last_name(src.text(item.child_by_field_name("return_type"))) == "Attribute":
                cls.members.add(snake(name))
            relation = _PHP_RELATION.search(text)
            if relation:
                target = last_name(relation.group(2))
                (cls.one if relation.group(1) in _PHP_ONE else cls.many)[name] = cls.name if target in ("self", "static") else target
                if relation.group(1) == "belongsTo":
                    cls.keys[name] = relation.group(3) or f"{snake(name)}_id"


def in_namespace(path: str, namespaces: set[str]) -> bool:
    """Whether `Blog::Api::Page` is inside one of the namespaces."""
    return any(path == n or path.startswith(f"{n}::") for n in namespaces)


def _full(cls: _Class) -> str:
    """The class's name with its namespace."""
    space = re.search(rb"^[ \t]*(?:<\?php\s+)?namespace\s+([\w\\]+)", cls.src.source, re.M) if cls.src.grammar == "php" else None
    return f"{space.group(1).decode()}\\{cls.name}" if space else cls.full_name


def _table_for(cls: _Class, tables: dict[str, set[str]]) -> str | None:
    """The table a class stands for: the one it names, else the one its framework would name."""
    if cls.table:
        return cls.table if cls.table in tables else cls.table.split(".")[-1] if cls.table.split(".")[-1] in tables else None
    if cls.src.grammar == "python":
        folders = PurePosixPath(cls.src.path).with_suffix("").parts
        likely = [f"{folder}_{cls.name.lower()}" for folder in reversed(folders)] + [snake(cls.name)]
    else:
        likely = _plurals("_".join(snake(p) for p in cls.full_name.split("::"))) + _plurals(snake(cls.name))
    return next((t for t in likely if t in tables), None)


def find_models(files: Sequence[SourceFile], schema: dict, skipped: list[str] | None = None) -> dict[str, Model]:
    """The models of `schema`'s tables, by class name. Two models that share a name but not a table are both left out: an object of
    that name could be either. In Ruby the one outside any namespace stays, and is not meant inside the other's namespace. Files too deeply nested to read are added to `skipped`."""
    tables = {t["name"]: {c["name"] for c in t["columns"]} for t in schema.get("tables") or []}
    where: dict[str, list[SourceFile]] = defaultdict(list)
    bases: dict[str, set[str]] = defaultdict(set)
    wanted: dict[str, SourceFile] = {}
    for src in files:
        if src.language not in _CLASS:
            continue
        for match in _CLASS[src.language].finditer(src.source.decode("utf-8", "replace")):
            name = last_name(match.group(1))
            where[name].append(src)
            bases[name].update(last_name(b) for b in (match.group(2) or "").split(",") if b.strip())
        if _NAMES_A_TABLE.search(src.source):
            wanted[src.path] = src
    children = defaultdict(set)
    for name, parents in bases.items():
        for parent in parents:
            children[parent].add(name)
    grown, queue = set(), list(_ROOTS)
    while queue:
        for name in children[queue.pop()] - grown:
            grown.add(name)
            queue.append(name)
            wanted.update((s.path, s) for s in where[name])

    classes: dict[str, list[_Class]] = defaultdict(list)
    read: set[str] = set()
    while wanted.keys() - read:
        for path in sorted(wanted.keys() - read):
            read.add(path)
            try:
                found = _read_classes(wanted[path])
            except RecursionError:
                if skipped is not None:
                    skipped.append(path)
                continue
            for cls in found:
                classes[cls.name].append(cls)
                for parent in cls.bases:
                    if parent not in _ROOTS:
                        wanted.update((s.path, s) for s in where.get(parent, ()))

    def lineage(cls: _Class) -> list[_Class]:
        """The class, then its parents and mixins, nearest first."""
        order, queue, seen = [], [cls], set()
        while queue:
            item = queue.pop(0)
            if id(item) in seen:
                continue
            seen.add(id(item))
            order.append(item)
            queue += [c for base in item.bases for c in classes.get(base, ()) if c.src.grammar == cls.src.grammar]
        return order

    models: dict[str, Model] = {}
    paths: dict[str, dict[str, str]] = {}
    for name, same_name in classes.items():
        choices: dict[str, list[_Class]] = defaultdict(list)
        for cls in same_name:
            line = lineage(cls)
            if cls.abstract or not any(c.table or _ROOTS & set(c.bases) for c in line):
                continue
            table = next((t for t in (_table_for(c, tables) for c in line if not c.abstract) if t), None)
            if table:
                choices[table].append(cls)
        plain = [table for table, found in choices.items() if all(c.src.grammar != "ruby" or "::" not in c.full_name for c in found)]
        if len(choices) != 1 and (len(plain) != 1 or any(c.src.grammar != "ruby" for found in choices.values() for c in found)):
            continue
        table = plain[0] if len(choices) != 1 else next(iter(choices))
        found = choices[table]
        cls = found[0]
        model = models[name] = Model(name, cls.src.path, table, tables[table], files={c.src.path for c in found}, full={_full(c) for c in found})
        model.others = {s.path for s in where[name]} - model.files
        model.rivals = {c.full_name.rpartition("::")[0] for t, others in choices.items() if t != table for c in others}
        for item in lineage(cls):
            paths[name] = item.paths | paths.get(name, {})
            model.one = item.one | model.one
            model.many = item.many | model.many
            model.members |= item.members
            model.stands_in |= item.stands_in
            model.keys = item.keys | model.keys
            if model.parent is None and item is not cls and not item.abstract and _table_for(item, tables) not in (None, table):
                model.parent = item.name
    for model in models.values():
        for relations in (model.one, model.many):
            for relation, target in list(relations.items()):
                written = paths[model.name].get(relation, target).removeprefix("::")
                if target in models and models[target].rivals and (written != target or any(in_namespace(f, models[target].rivals) for f in model.full)):
                    del relations[relation]
    for same_name in classes.values():
        for cls in same_name:
            for target, back, single in cls.reverse:
                if target in models and cls.name in models:
                    side = models[target].one if single else models[target].many
                    if back not in models[target].one and back not in models[target].many:
                        side[back] = cls.name
                        if single and any(cls.many.get(name) == target for name in cls.many):  # the other end of a list holds the key
                            models[target].keys.setdefault(back, f"{back}_id")
    return models
