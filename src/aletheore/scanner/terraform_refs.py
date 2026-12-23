"""Static Terraform resource references, confined to the containing module.

No Terraform commands, credentials, state, values, or expressions are read
beyond the source syntax needed to identify the named resources.
"""
import re
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

from tree_sitter import Language, Parser
import tree_sitter_hcl

from aletheore.safe_io import mapped_or_read
from aletheore.scanner.detect import _iter_source_files

_LANGUAGE = Language(tree_sitter_hcl.language())
_NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_-]*$')
_MAX_SITES = 5
_MAX_EDGES = 50_000
_PARSE_CHUNK_BYTES = 64 * 1024


def _text(node, source):
    return source[node.start_byte:node.end_byte].decode('utf-8', 'replace')


@contextmanager
def _mapped_source(path: Path):
    """Expose a file through a read-only mapping instead of copying all bytes."""
    with path.open('rb') as stream:
        if path.stat().st_size == 0:
            yield b''
            return
        with mapped_or_read(stream) as source:
            yield source


def _parse(source):
    """Parse through a callback so tree-sitter requests bounded source slices."""
    tree = Parser(_LANGUAGE).parse(
        lambda byte_offset, _point: source[byte_offset:byte_offset + _PARSE_CHUNK_BYTES]
    )
    return tree.root_node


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
            with _mapped_source(path) as source:
                root = _parse(source)
                spans = []
                for body in root.named_children:
                    if body.type != 'body':
                        continue
                    for node in body.named_children:
                        if node.type != 'block':
                            continue
                        address = _resource(node, source)
                        if address:
                            resources[(path.parent, address)].append({'source': rel, 'line': node.start_point.row + 1})
                            spans.append((node.start_byte, node.end_byte, address))
                if spans:
                    files.append((path, rel, spans))
        except OSError:
            skipped.append({'path': rel, 'reason': 'unreadable'})
            continue
        if root.has_error:
            skipped.append({'path': rel, 'reason': 'parse errors; partial results'})
    edges = []
    edge_limit_reached = False
    for path, rel, spans in files:
        if edge_limit_reached:
            break
        selected = {(start, end): address for start, end, address in spans}
        try:
            with _mapped_source(path) as source:
                root = _parse(source)
                for body in root.named_children:
                    if body.type != 'body':
                        continue
                    for block in body.named_children:
                        address = selected.get((block.start_byte, block.end_byte))
                        if address is None:
                            continue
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
                            sites = resources.get((path.parent, target), [])[:_MAX_SITES]
                            for site in sites:
                                if len(edges) >= _MAX_EDGES:
                                    edge_limit_reached = True
                                    break
                                edges.append({'from': address, 'to': target, 'source': rel, 'line': node.start_point.row + 1,
                                              'target_source': site['source'], 'target_line': site['line'],
                                              'evidence_type': 'static', 'parser': 'tree-sitter-hcl', 'confidence': 'matched'})
                            if edge_limit_reached:
                                break
                        if edge_limit_reached:
                            break
                    if edge_limit_reached:
                        break
                if edge_limit_reached:
                    break
        except OSError:
            skipped.append({'path': rel, 'reason': 'unreadable'})
    result = {'edges': edges, 'skipped_files': sorted(skipped, key=lambda x: (x['path'], x['reason'])),
              'limitations': 'Literal references between declared resources in the same module directory only; no evaluation, state or plan.'}
    if edge_limit_reached:
        result['truncated'] = True
        result['truncation_reason'] = f'Terraform reference edge limit ({_MAX_EDGES}) reached; remaining files were not scanned.'
    edges.sort(key=lambda item: (item['source'], item['line'], item['from'], item['to'], item['target_source'], item['target_line']))
    return result
