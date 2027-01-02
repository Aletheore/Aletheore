"""The first prototype per-function digest (no LLM): signature, decorators/annotations, ordered calls, returns,
raises/throws, with line numbers; Python, Java and JS/TS only. Kept so the first results table can be reproduced; the
`facts` arm (aletheore.function_facts) replaces it."""
import tree_sitter_python as tsp, tree_sitter_java as tsj, tree_sitter_typescript as tst, tree_sitter_javascript as tsjs
from tree_sitter import Language, Parser
from pathlib import Path

LANGS = {
    ".py": (Language(tsp.language()), "py"),
    ".java": (Language(tsj.language()), "java"),
    ".ts": (Language(tst.language_typescript()), "js"),
    ".tsx": (Language(tst.language_tsx()), "js"),
    ".js": (Language(tsjs.language()), "js"),
    ".jsx": (Language(tsjs.language()), "js"),
}
FUNC = {"py": {"function_definition"}, "java": {"method_declaration", "constructor_declaration"},
        "js": {"function_declaration", "method_definition", "arrow_function", "function_expression", "function", "generator_function_declaration"}}
CALL = {"py": {"call"}, "java": {"method_invocation", "object_creation_expression"}, "js": {"call_expression", "new_expression"}}
RET = {"return_statement"}
RAISE = {"raise_statement", "throw_statement"}


def txt(n, src, cap=100):
    s = src[n.start_byte:n.end_byte].decode("utf8", "ignore")
    s = " ".join(s.split())
    return s if len(s) <= cap else s[:cap] + "…"


def callee(n, src, k):
    if k == "py":
        f = n.child_by_field_name("function")
    elif k == "java":
        if n.type == "object_creation_expression":
            t = n.child_by_field_name("type")
            return "new " + (txt(t, src, 40) if t else "?")
        o = n.child_by_field_name("object"); nm = n.child_by_field_name("name")
        return (txt(o, src, 40) + "." if o else "") + (txt(nm, src, 40) if nm else "?")
    else:
        f = n.child_by_field_name("function") or n.child_by_field_name("constructor")
    return txt(f, src, 60) if f else "?"


def first_args(n, src, k, cap=60):
    a = n.child_by_field_name("arguments")
    if not a:
        return ""
    return txt(a, src, cap)


def name_of(n, src, k):
    nm = n.child_by_field_name("name")
    if nm:
        return txt(nm, src, 60)
    p = n.parent
    if p is not None and p.type == "variable_declarator":
        nn = p.child_by_field_name("name")
        if nn:
            return txt(nn, src, 60)
    if p is not None and p.type == "pair":
        kk = p.child_by_field_name("key")
        if kk:
            return txt(kk, src, 60)
    if p is not None and p.type == "arguments" and p.parent is not None and p.parent.type == "call_expression":
        c = p.parent
        f = c.child_by_field_name("function")
        first = p.named_children[0] if p.named_children else None
        return f"inline handler of {txt(f, src, 40) if f else '?'}({txt(first, src, 40) if first and first is not n else ''})"
    return "<anonymous>"


def decorators(n, src, k):
    out = []
    if k == "py":
        p = n.parent
        if p is not None and p.type == "decorated_definition":
            for c in p.children:
                if c.type == "decorator":
                    out.append(txt(c, src, 110))
    elif k == "java":
        for c in n.children:
            if c.type == "modifiers":
                for m in c.children:
                    if "annotation" in m.type:
                        out.append(txt(m, src, 110))
    return out


def events(n, src, k, out):
    for c in n.children:
        if c.type in FUNC[k]:
            continue
        if c.type in CALL[k]:
            out["calls"].append((c.start_point[0] + 1, callee(c, src, k), first_args(c, src, k)))
        elif c.type in RET:
            out["returns"].append((c.start_point[0] + 1, txt(c, src, 110)))
        elif c.type in RAISE:
            out["raises"].append((c.start_point[0] + 1, txt(c, src, 110)))
        events(c, src, k, out)


def funcs(n, k, acc):
    if n.type in FUNC[k]:
        acc.append(n)
    for c in n.children:
        funcs(c, k, acc)


def digest_file(path, rel, cap=5000):
    p = Path(path)
    lang = LANGS.get(p.suffix)
    if not lang:
        return ""
    L, k = lang
    src = p.read_bytes()
    parser = Parser(L)
    tree = parser.parse(src)
    fl = []
    funcs(tree.root_node, k, fl)
    lines = [f"DIGEST {rel} (deterministic extract: calls in order, returns, raises, with line numbers)"]
    for f in fl:
        body = f.child_by_field_name("body")
        if body is None:
            continue
        o = {"calls": [], "returns": [], "raises": []}
        events(body, src, k, o)
        if f.type == "arrow_function" and body.type != "statement_block":
            o["returns"].append((body.start_point[0] + 1, "=> " + txt(body, src, 110)))
        params = f.child_by_field_name("parameters")
        ret = f.child_by_field_name("return_type") or f.child_by_field_name("type")
        head = f"- {name_of(f, src, k)}({txt(params, src, 140)[1:-1] if params else ''})"
        if ret is not None and k != "java":
            head += " -> " + txt(ret, src, 40)
        elif ret is not None and k == "java":
            head = f"- {txt(ret, src, 40)} " + head[2:]
        head += f"  [L{f.start_point[0]+1}-{f.end_point[0]+1}]"
        lines.append(head)
        for d in decorators(f, src, k):
            lines.append(f"    decorator: {d}")
        seen = []; last = (None, "")
        for ln, c, a in o["calls"]:
            full = c + a
            if last[0] == ln and c in last[1]:
                continue
            last = (ln, full)
            seen.append(f"{c}{a if len(a) < 60 else a[:57] + '…'}@L{ln}")
        if seen:
            lines.append("    calls: " + "; ".join(seen[:14]) + (" …" if len(seen) > 14 else ""))
        for ln, r in o["returns"][:4]:
            lines.append(f"    L{ln}: {r}")
        for ln, r in o["raises"][:4]:
            lines.append(f"    L{ln}: {r}")
    out = "\n".join(lines)
    return out if len(out) <= cap else out[:cap] + "\n…(digest truncated)"


if __name__ == "__main__":
    import sys
    print(digest_file(sys.argv[1], sys.argv[1]))
