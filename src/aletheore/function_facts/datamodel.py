"""Types and their fields: what a class, struct, interface, record or enum declares, with the annotations, struct tags,
`Field(...)` calls and defaults a reader needs ("is it required, what is the default, what does it point at").

Covered: Python, Java, Kotlin, C#, TypeScript/JavaScript, Go, Rust, PHP, Swift, C and C++. Ruby declares fields at run
time (`attr_accessor`, migrations), so it is not covered here. SQL tables come from the schema evidence, not from this
module (see render.schema_card)."""
from __future__ import annotations

import re
from typing import Callable

from tree_sitter import Node

from .engine import _parser, text_of
from .model import FieldFacts, TypeFacts
from .spec import LanguageSpec

MAX_FIELDS = 40
_RELATION = re.compile(r"OneToMany|ManyToOne|OneToOne|ManyToMany|ForeignKey|relationship\(|belongs_to|has_many|JoinColumn|references", re.I)
_CONSTRAINT_CALLS = re.compile(r"^(Field|Column|mapped_column|relationship|ForeignKey|Query|Body|Path|Header|Cookie|Form|Depends|validator|\w+Field)\(")


def _t(node: Node | None, src: bytes, cap: int = 160) -> str:
    return text_of(node, src, cap)


def _strip_annotation(s: str) -> str:
    return s[1:].strip() if s.startswith(":") else s


def _names(node: Node, field: str, src: bytes) -> list[str]:
    out = []
    for i, c in enumerate(node.children):
        if node.field_name_for_child(i) == field:
            out.append(_t(c, src, 80))
    return out


# ---- per-language extractors: (type node, source) -> (bases, annotations, fields) -------------------------------------

def _python(node: Node, src: bytes):
    sup = node.child_by_field_name("superclasses")
    bases = tuple(_t(c, src, 80) for c in sup.named_children) if sup is not None else ()
    annotations: tuple[str, ...] = ()
    if node.parent is not None and node.parent.type == "decorated_definition":
        annotations = tuple(_t(c, src, 120) for c in node.parent.children if c.type == "decorator")
    fields = []
    body = node.child_by_field_name("body")
    for stmt in (body.named_children if body is not None else []):
        a = stmt.named_children[0] if stmt.type == "expression_statement" and stmt.named_children else None
        if a is None or a.type != "assignment":
            continue
        left, typ, right = a.child_by_field_name("left"), a.child_by_field_name("type"), a.child_by_field_name("right")
        if left is None or left.type != "identifier":
            continue
        default = _t(right, src, 120) if right is not None else None
        cons = (default,) if default and _CONSTRAINT_CALLS.match(default) else ()
        fields.append(FieldFacts(_t(left, src, 80), _t(typ, src, 80), cons, default, stmt.start_point[0] + 1))
    return bases, annotations, fields


def _java_like_fields(body: Node | None, src: bytes) -> list[FieldFacts]:
    fields = []
    for c in (body.named_children if body is not None else []):
        if c.type == "field_declaration":
            mods = next((m for m in c.children if m.type == "modifiers"), None)
            cons = [_t(m, src, 120) for m in (mods.children if mods is not None else []) if "annotation" in m.type]
            cons += [w for w in (_t(mods, src).split() if mods is not None else []) if w in ("static", "final")]
            typ = _t(c.child_by_field_name("type"), src, 80)
            for d in [x for x in c.children if x.type == "variable_declarator"]:
                v = d.child_by_field_name("value")
                fields.append(FieldFacts(_t(d.child_by_field_name("name"), src, 80), typ, tuple(cons), _t(v, src, 120) if v is not None else None, c.start_point[0] + 1))
        elif c.type == "enum_constant":
            fields.append(FieldFacts(_t(c.child_by_field_name("name"), src, 80), "", ("enum member",), None, c.start_point[0] + 1))
    return fields


def _java(node: Node, src: bytes):
    mods = next((m for m in node.children if m.type == "modifiers"), None)
    annotations = tuple(_t(m, src, 120) for m in (mods.children if mods is not None else []) if "annotation" in m.type)
    bases = []
    for field in ("superclass", "interfaces"):
        n = node.child_by_field_name(field)
        if n is not None:
            bases += [_t(x, src, 80) for x in _flatten_types(n)]
    fields = _java_like_fields(node.child_by_field_name("body"), src)
    params = node.child_by_field_name("parameters")
    if node.type == "record_declaration" and params is not None:
        for p in params.named_children:
            fields.append(FieldFacts(_t(p.child_by_field_name("name"), src, 80), _t(p.child_by_field_name("type"), src, 80), (), None, p.start_point[0] + 1))
    return tuple(bases), annotations, fields


def _flatten_types(node: Node) -> list[Node]:
    if node.type in ("type_identifier", "generic_type", "scoped_type_identifier"):
        return [node]
    return [x for c in node.named_children for x in _flatten_types(c)]


def _kotlin(node: Node, src: bytes):
    fields = []
    primary = next((c for c in node.children if c.type == "primary_constructor"), None)
    params = next((c for c in primary.children if c.type == "class_parameters"), None) if primary is not None else None
    for p in (params.named_children if params is not None else []):
        kids = p.named_children
        name = next((k for k in kids if k.type == "identifier"), None)
        typ = next((k for k in kids if k.type in ("user_type", "nullable_type")), None)
        default = next((k for k in kids if k != name and k != typ and k.type not in ("modifiers", "binding_pattern_kind")), None)
        fields.append(FieldFacts(_t(name, src, 80), _t(typ, src, 80), (), _t(default, src, 120) if default is not None else None, p.start_point[0] + 1))
    body = next((c for c in node.children if c.type in ("class_body", "enum_class_body")), None)
    for c in (body.named_children if body is not None else []):
        if c.type == "property_declaration":
            decl = next((k for k in c.children if k.type == "variable_declaration"), None)
            mods = next((k for k in c.children if k.type == "modifiers"), None)
            cons = tuple(_t(m, src, 120) for m in (mods.children if mods is not None else []) if m.type == "annotation")
            kids = decl.named_children if decl is not None else []
            name = next((k for k in kids if k.type == "identifier"), None)
            typ = next((k for k in kids if k.type != "identifier"), None)
            default = next((k for k in c.named_children if k != decl and k != mods), None)
            fields.append(FieldFacts(_t(name, src, 80), _t(typ, src, 80), cons, _t(default, src, 120) if default is not None else None, c.start_point[0] + 1))
        elif c.type == "enum_entry":
            fields.append(FieldFacts(_t(c.named_children[0] if c.named_children else None, src, 80), "", ("enum member",), None, c.start_point[0] + 1))
    kind_mods = next((m for m in node.children if m.type == "modifiers"), None)
    annotations = tuple(_t(m, src, 120) for m in (kind_mods.children if kind_mods is not None else []) if m.type == "annotation")
    return (), annotations, fields


def _csharp(node: Node, src: bytes):
    fields = []
    body = node.child_by_field_name("body")
    for c in (body.named_children if body is not None else []):
        cons = tuple(_t(a, src, 120) for a in c.children if a.type == "attribute_list")
        if c.type == "property_declaration":
            v = c.child_by_field_name("value")
            fields.append(FieldFacts(_t(c.child_by_field_name("name"), src, 80), _t(c.child_by_field_name("type"), src, 80), cons, _t(v, src, 120) if v is not None else None, c.start_point[0] + 1))
        elif c.type == "field_declaration":
            decl = next((k for k in c.children if k.type == "variable_declaration"), None)
            if decl is None:
                continue
            typ = _t(decl.child_by_field_name("type"), src, 80)
            mods = tuple(w for w in (_t(m, src, 20) for m in c.children if m.type == "modifier") if w in ("const", "static", "readonly"))
            for d in [x for x in decl.children if x.type == "variable_declarator"]:
                name_node = d.child_by_field_name("name")
                # tree-sitter hands back a new wrapper per call, so nodes are compared with ==, never `is`
                v = next((k for k in d.named_children if k != name_node), None)
                fields.append(FieldFacts(_t(name_node, src, 80), typ, (*cons, *mods), _t(v, src, 120) if v is not None else None, c.start_point[0] + 1))
        elif c.type == "enum_member_declaration":
            fields.append(FieldFacts(_t(c.child_by_field_name("name"), src, 80), "", ("enum member",), None, c.start_point[0] + 1))
    bases = next((c for c in node.children if c.type == "base_list"), None)
    annotations = tuple(_t(c, src, 120) for c in node.children if c.type == "attribute_list")
    return tuple(_t(b, src, 80) for b in (bases.named_children if bases is not None else [])), annotations, fields


def _decorators_of(node: Node, src: bytes) -> tuple[str, ...]:
    """Decorators on the class, or on the `export` in front of it."""
    outer = node.parent if node.parent is not None and node.parent.type == "export_statement" else None
    return tuple(_t(c, src, 120) for n in (outer, node) if n is not None for c in n.children if c.type == "decorator")


def _typescript(node: Node, src: bytes):
    fields = []
    body = node.child_by_field_name("body") or node.child_by_field_name("value")
    for c in (body.named_children if body is not None else []):
        if c.type in ("property_signature", "public_field_definition", "field_definition"):
            cons = [_t(d, src, 120) for d in c.children if d.type == "decorator"]
            if "?:" in _t(c, src, 200) or "?" in [x.type for x in c.children]:
                cons.append("optional")
            if any(x.type == "readonly" or _t(x, src, 20) == "readonly" for x in c.children):
                cons.append("readonly")
            typ = c.child_by_field_name("type")
            v = c.child_by_field_name("value")
            fields.append(FieldFacts(_t(c.child_by_field_name("name"), src, 80), _strip_annotation(_t(typ, src, 80)), tuple(cons), _t(v, src, 120) if v is not None else None, c.start_point[0] + 1))
        elif c.type in ("enum_assignment", "property_identifier"):
            v = c.child_by_field_name("value")
            fields.append(FieldFacts(_t(c.child_by_field_name("name") or c, src, 80), "", ("enum member",), _t(v, src, 80) if v is not None else None, c.start_point[0] + 1))
    heritage = next((c for c in node.children if c.type == "class_heritage"), None) or next((c for c in node.children if c.type in ("extends_type_clause",)), None)
    return tuple(_t(heritage, src, 120).replace("extends ", "").replace("implements ", "").split(",")) if heritage is not None else (), _decorators_of(node, src), fields


def _go_fields(lst: Node | None, src: bytes, prefix: str = "", depth: int = 0) -> list[FieldFacts]:
    fields = []
    for c in (lst.named_children if lst is not None else []):
        if c.type != "field_declaration":
            continue
        tag = c.child_by_field_name("tag")
        cons = tuple(re.findall(r'\w+:"[^"]*"', _t(tag, src, 200))) if tag is not None else ()
        type_node = c.child_by_field_name("type")
        typ = _t(type_node, src, 80)
        nested = next((k for k in (type_node.children if type_node is not None else []) if k.type == "field_declaration_list"), None)
        for n in _names(c, "name", src) or [typ]:
            if nested is not None and depth < 3:
                # an anonymous struct: its own fields carry the tags that matter (`User struct { Name string `binding:"required"` }`)
                fields.extend(_go_fields(nested, src, f"{prefix}{n}.", depth + 1))
            else:
                fields.append(FieldFacts(prefix + n, typ, cons, None, c.start_point[0] + 1))
    return fields


def _go(node: Node, src: bytes):
    st = node.child_by_field_name("type")
    lst = next((c for c in (st.children if st is not None else []) if c.type == "field_declaration_list"), None)
    return (), (), _go_fields(lst, src)


def _rust(node: Node, src: bytes):
    annotations = []
    prev = node.prev_sibling
    while prev is not None and prev.type == "attribute_item":
        annotations.insert(0, _t(prev, src, 120))
        prev = prev.prev_sibling
    fields, pending = [], []
    body = node.child_by_field_name("body")
    for c in (body.named_children if body is not None else []):
        if c.type == "attribute_item":
            pending.append(_t(c, src, 120))
        elif c.type == "field_declaration":
            fields.append(FieldFacts(_t(c.child_by_field_name("name"), src, 80), _t(c.child_by_field_name("type"), src, 80), tuple(pending), None, c.start_point[0] + 1))
            pending = []
        elif c.type == "enum_variant":
            payload = c.child_by_field_name("body")
            fields.append(FieldFacts(_t(c.child_by_field_name("name"), src, 80), _t(payload, src, 80), ("enum member", *pending), None, c.start_point[0] + 1))
            pending = []
    return (), tuple(annotations), fields


def _php_attributes(node: Node, src: bytes) -> tuple[str, ...]:
    attributes = node.child_by_field_name("attributes")
    return tuple(_t(c, src, 120) for c in attributes.named_children) if attributes is not None else ()


def _php(node: Node, src: bytes):
    fields = []
    body = node.child_by_field_name("body")
    for c in (body.named_children if body is not None else []):
        if c.type == "const_declaration":
            vis = next((_t(k, src, 20) for k in c.children if k.type == "visibility_modifier"), "")
            for el in [k for k in c.children if k.type == "const_element"]:
                kids = el.named_children
                if len(kids) >= 2:
                    fields.append(FieldFacts(_t(kids[0], src, 80), "", ("const", vis) if vis else ("const",), _t(kids[-1], src, 160), c.start_point[0] + 1))
            continue
        if c.type != "property_declaration":
            continue
        vis = next((_t(k, src, 20) for k in c.children if k.type == "visibility_modifier"), "")
        typ = _t(c.child_by_field_name("type"), src, 80)
        for el in [k for k in c.children if k.type == "property_element"]:
            d = el.child_by_field_name("default_value")
            fields.append(FieldFacts(_t(el.child_by_field_name("name"), src, 80), typ, (vis,) if vis else (), _t(d, src, 160) if d is not None else None, c.start_point[0] + 1))
    base = next((c for c in node.children if c.type == "base_clause"), None)
    return tuple(_t(b, src, 80) for b in (base.named_children if base is not None else [])), _php_attributes(node, src), fields


def _swift(node: Node, src: bytes):
    fields = []
    body = node.child_by_field_name("body")
    for c in (body.named_children if body is not None else []):
        if c.type == "property_declaration":
            kw = next((_t(k, src, 10) for k in c.children if k.type == "value_binding_pattern"), "")
            ta = next((k for k in c.children if k.type == "type_annotation"), None)
            v = c.child_by_field_name("value")
            fields.append(FieldFacts(_t(c.child_by_field_name("name"), src, 80), _strip_annotation(_t(ta, src, 80)), (kw,) if kw else (), _t(v, src, 120) if v is not None else None, c.start_point[0] + 1))
        elif c.type == "enum_entry":
            for n in _names(c, "name", src):
                fields.append(FieldFacts(n, "", ("enum member",), None, c.start_point[0] + 1))
    bases = [_t(c.child_by_field_name("inherits_from"), src, 80) for c in node.children if c.type == "inheritance_specifier"]
    mods = next((c for c in node.children if c.type == "modifiers"), None)
    annotations = tuple(_t(c, src, 120) for c in (mods.children if mods is not None else []) if c.type == "attribute")
    return tuple(bases), annotations, fields


def _c_like(node: Node, src: bytes):
    fields = []
    body = node.child_by_field_name("body")
    for c in (body.named_children if body is not None else []):
        if c.type != "field_declaration":
            continue
        cons = tuple(_t(k, src, 20) for k in c.children if k.type in ("storage_class_specifier", "type_qualifier"))
        d = c.child_by_field_name("default_value")
        fields.append(FieldFacts(_t(c.child_by_field_name("declarator"), src, 80), _t(c.child_by_field_name("type"), src, 80), cons, _t(d, src, 80) if d is not None else None, c.start_point[0] + 1))
    base = next((c for c in node.children if c.type == "base_class_clause"), None)
    annotations = tuple(_t(c, src, 120) for c in node.children if c.type == "attribute_declaration")
    return tuple(_t(b, src, 80) for b in (base.named_children if base is not None else [])), annotations, fields


_Extractor = Callable[[Node, bytes], tuple]

# language -> ({type node: kind}, extractor)
_LANGS: dict[str, tuple[dict[str, str], _Extractor]] = {
    "python": ({"class_definition": "class"}, _python),
    "java": ({"class_declaration": "class", "interface_declaration": "interface", "enum_declaration": "enum", "record_declaration": "record"}, _java),
    "kotlin": ({"class_declaration": "class", "object_declaration": "object"}, _kotlin),
    "csharp": ({"class_declaration": "class", "struct_declaration": "struct", "interface_declaration": "interface", "enum_declaration": "enum", "record_declaration": "record"}, _csharp),
    "typescript": ({"class_declaration": "class", "interface_declaration": "interface", "enum_declaration": "enum", "type_alias_declaration": "type"}, _typescript),
    "go": ({"type_spec": "struct"}, _go),
    "rust": ({"struct_item": "struct", "enum_item": "enum"}, _rust),
    "php": ({"class_declaration": "class", "trait_declaration": "trait"}, _php),
    "swift": ({"class_declaration": "class"}, _swift),
    "c": ({"struct_specifier": "struct"}, _c_like),
    "cpp": ({"struct_specifier": "struct", "class_specifier": "class"}, _c_like),
}


def extract_types(path: str, source: bytes, spec: LanguageSpec, root: Node | None = None) -> list[TypeFacts]:
    """Every type declaration in the file that has a field or an annotation. Pass `root` to reuse an existing parse."""
    if spec.name == "ruby":
        from . import ruby_data

        if root is None:
            root = _parser(spec.language_for(path)).parse(source).root_node
        try:
            return ruby_data.extract(path, source, root)
        except Exception:  # noqa: BLE001 - the data facts are an extra; never lose the functions over them
            return []
    entry = _LANGS.get(spec.name)
    if entry is None:
        return []
    kinds, extractor = entry
    if root is None:
        root = _parser(spec.language_for(path)).parse(source).root_node
    out: list[TypeFacts] = []
    stack: list[tuple[Node, tuple[str, ...]]] = [(root, ())]
    while stack:
        node, outer = stack.pop()
        names = outer
        if node.is_named and node.type in kinds:
            if spec.name == "go" and (node.child_by_field_name("type") is None or node.child_by_field_name("type").type != "struct_type"):
                pass
            elif spec.name == "typescript" and node.type == "type_alias_declaration" and (node.child_by_field_name("value") is None or node.child_by_field_name("value").type != "object_type"):
                pass
            elif node.type in ("struct_specifier", "class_specifier") and node.child_by_field_name("body") is None:
                pass
            else:
                name = _t(node.child_by_field_name("name"), source, 80)
                try:
                    bases, annotations, fields = extractor(node, source)
                except Exception:  # noqa: BLE001 - one odd declaration must not lose the rest of the file
                    bases, annotations, fields = (), (), []
                kind = kinds[node.type]
                if spec.name == "kotlin" and any(c.type == "enum_class_body" for c in node.children):
                    kind = "enum"
                if spec.name == "swift" and any(c.type == "enum_class_body" for c in node.children):
                    kind = "enum"
                if name and (fields or annotations):
                    cut = max(0, len(fields) - MAX_FIELDS)
                    kept = tuple(fields[:MAX_FIELDS])
                    rel = tuple(f"{f.name}: {f.type_text} ({m.group(0)})" for f in kept for m in [_RELATION.search(" ".join((*f.constraints, f.default or "")))] if m)
                    out.append(TypeFacts(path, ".".join((*outer, name)), kind, node.start_point[0] + 1, kept, tuple(b for b in bases if b), rel, annotations, node.end_point[0] + 1, cut))
                names = (*outer, name) if name else outer
        if node.type in spec.function_nodes:
            continue          # a type declared inside a function body is not part of the data model
        for child in reversed(node.children):
            if child.is_named:
                stack.append((child, names))
    from .values import extract_values

    try:
        out.extend(extract_values(path, source, root, spec.name))
    except Exception:  # noqa: BLE001 - the values are an extra; a failure here must not lose the types  # nosec B110
        pass
    out.sort(key=lambda t: (t.start_line, t.name))
    return out
