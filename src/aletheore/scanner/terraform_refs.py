"""Static Terraform resource references, confined to the containing module.

No Terraform commands, credentials, state, values, or expressions are read
beyond the source syntax needed to identify the named resources.
"""
import re
from collections import defaultdict

from tree_sitter import Language, Parser
import tree_sitter_hcl

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.detect import _iter_source_files

_LANGUAGE = Language(tree_sitter_hcl.language())
_NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_-]*$')
_MAX_SITES = 5
_MAX_EDGES = 50_000
_MAX_BYTES = 2 * 1024 * 1024


def _text(node, source):
    return source[node.start_byte:node.end_byte].decode('utf-8', 'replace')


def _resource(node, source):
    children = node.named_children
    if len(children) < 3 or children[0].type != 'identifier':
        return None
    kind = _text(children[0], source)
    if kind not in {'resource', 'data'} or children[1].type != 'string_lit' or children[2].type != 'string_lit':
        return None
    labels = [_text(n, source) for n in children[1:3]]
    if any(len(x) < 2 or x[0] != '"' or x[-1] != '"' or not _NAME.fullmatch(x[1:-1]) for x in labels):
        return None
    address = '.'.join(x[1:-1] for x in labels)
    return ('data.' if kind == 'data' else '') + address


def detect_terraform_references(repo_path, ignored_paths=None):
    files, resources, skipped = [], defaultdict(list), []
    for path in _iter_source_files(repo_path, ignored_paths):
        if path.suffix != '.tf':
            continue
        rel = path.relative_to(repo_path).as_posix()
        try:
            if path.stat().st_size > _MAX_BYTES:
                skipped.append({'path': rel, 'reason': 'file too large'})
                continue
            source = read_bytes_or_none(path)
        except OSError:
            source = None
        if source is None:
            skipped.append({'path': rel, 'reason': 'unreadable'})
            continue
        root = Parser(_LANGUAGE).parse(source).root_node
        if root.has_error:
            skipped.append({'path': rel, 'reason': 'parse errors; partial results'})
        # Only top-level blocks declare resources. A nested block named
        # "resource" is just provider configuration, not a declaration.
        for body in root.named_children:
            if body.type != 'body':
                continue
            for node in body.named_children:
                if node.type != 'block':
                    continue
                address = _resource(node, source)
                if address:
                    resources[(path.parent, address)].append({'source': rel, 'line': node.start_point.row + 1})
                    files.append((path, rel, source, node, address))
    edges = []
    for path, rel, source, block, address in files:
        stack = [block]
        while stack:
            node = stack.pop()
            stack.extend(reversed(node.named_children))
            if node.type != 'expression':
                continue
            children = node.named_children
            if not children or children[0].type != 'variable_expr':
                continue
            parts = [_text(children[0], source)]
            for child in children[1:]:
                if child.type != 'get_attr':
                    break
                parts.append(_text(child, source).lstrip('.'))
            count = 3 if parts[0] == 'data' else 2
            if len(parts) < count:
                continue
            target = '.'.join(parts[:count])
            sites = resources.get((path.parent, target), [])[:_MAX_SITES]  # the same address declared many times
            if len(edges) >= _MAX_EDGES:
                break
            for site in sites:
                edges.append({'from': address, 'to': target, 'source': rel, 'line': node.start_point.row + 1,
                              'target_source': site['source'], 'target_line': site['line'],
                              'evidence_type': 'static', 'parser': 'tree-sitter-hcl', 'confidence': 'matched'})
    edges.sort(key=lambda item: (item['source'], item['line'], item['from'], item['to'], item['target_source'], item['target_line']))
    return {'edges': edges, 'skipped_files': sorted(skipped, key=lambda x: (x['path'], x['reason'])),
            'limitations': 'Literal references between declared resources in the same module directory only; no evaluation, state or plan.'}
