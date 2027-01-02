"""Calls whose target is worked out at run time: a computed name, a table of functions, reflection, code in a string.

Nothing in the source says what these run, so the function that makes one is marked `dynamic` and never read as complete."""
from __future__ import annotations

import re

from tree_sitter import Node

from .cut import one_line
from .spec import LanguageSpec

_SUBSCRIPTS = frozenset({"subscript", "subscript_expression", "index_expression", "element_access_expression"})
_ARGUMENTS = frozenset({"arguments", "argument_list", "value_arguments", "call_suffix"})
# text that names one thing: a string with nothing filled in, a symbol, a number, a class
_FIXED = re.compile(r"""(?:[@rbuRBU]{0,2}(?:"[^"{$\\#]*"|'[^'{$\\#]*'|`[^`$]*`)|:\w+[?!=]?|\d+|typeof\s*\(.*\)|[\w.\\]+(?:\.|::)class)""")

# always decided at run time
_ALWAYS = {
    "python": re.compile(r"(?:^|\bbuiltins\.)(?:eval|exec)$"),
    "typescript": re.compile(r"^(?:(?:window|globalThis)\.)?eval$|^new Function$|^Function$|\bReflect\.(?:apply|construct)$"),
    "java": re.compile(r"\.invoke(?:Exact)?$"),
    "kotlin": re.compile(r"\??\.(?:invoke|callBy)$"),
    "csharp": re.compile(r"\??\.(?:Invoke|DynamicInvoke|InvokeMember)$"),
    "go": re.compile(r"\.MethodByName\s*\(.*\)\s*\.Call$|\breflect\.\w+\s*\(.*\)\s*\.Call$"),
    "php": re.compile(r"^\\?(?:eval|call_user_func(?:_array)?)$|^\$\w+$|(?:->|::)\s*\{?\s*\$\w+\s*\}?$|^new \$"),
    "ruby": re.compile(r"^(?:Kernel\.)?eval$|\]\s*&?\.call$|&?\.$"),           # `cb.(1)`
    "swift": re.compile(r"^NS(?:SelectorFromString|ClassFromString)$"),
    "c": re.compile(r"(?:->|\.)\s*\w+$"),                    # a function pointer kept in a struct
}
# decided at run time when the first argument that names the target is computed
_BY_NAME = {
    "python": re.compile(r"(?:^|\.)(?:__import__|import_module|methodcaller)$"),
    "typescript": re.compile(r"^(?:require|import)$"),
    "java": re.compile(r"\bClass\.forName$"),
    "kotlin": re.compile(r"\bClass\.forName$"),
    "csharp": re.compile(r"\b(?:Activator\.CreateInstance|Type\.GetType)$"),
    "ruby": re.compile(r"(?:^|\.)(?:send|public_send|__send__|const_get|instance_eval|class_eval|module_eval|define_method)$"),
}
_GETATTR = re.compile(r"(?:^|\.)getattr$")


def _argument(args: Node | None, index: int, src: bytes) -> str | None:
    given = [a for a in args.named_children if "comment" not in a.type] if args is not None else []
    return one_line(src[given[index].start_byte:given[index].end_byte]) if index < len(given) else None


def _computed(text: str | None) -> bool:
    return text is not None and _FIXED.fullmatch(text) is None


def is_dynamic(node: Node, spec: LanguageSpec, src: bytes) -> bool:
    args = node.child_by_field_name("arguments") or next((c for c in node.named_children if c.type in _ARGUMENTS), None)
    head = one_line(src[node.start_byte:args.start_byte if args is not None else node.end_byte]).rstrip().replace(" .", ".").replace(". ", ".")
    callee = node.child_by_field_name("function")
    if callee is None and spec.name in ("kotlin", "swift") and node.named_children:
        callee = node.named_children[0]                  # these grammars name no field for it
    if spec.name == "swift" and args is not None and src[args.start_byte:args.start_byte + 1] == b"[":
        return False                                     # `h[k]` alone reads an element and calls nothing
    if callee is not None and callee != args:
        if callee.type in _SUBSCRIPTS or (spec.name == "swift" and callee.type == "call_expression" and head.endswith("]")):
            return _computed(head[head.rfind("[") + 1:-1].strip())
        if callee.type == "parenthesized_expression" and callee.named_children and spec.name in ("c", "cpp", "rust"):
            return callee.named_children[0].type in ("pointer_expression", "field_expression")
    always = _ALWAYS.get(spec.name)
    if always is not None and always.search(head):
        return True
    if spec.name == "python" and _GETATTR.search(head):
        return _computed(_argument(args, 1, src))
    by_name = _BY_NAME.get(spec.name)
    return by_name is not None and by_name.search(head) is not None and _computed(_argument(args, 0, src))
