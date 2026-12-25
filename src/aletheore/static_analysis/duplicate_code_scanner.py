"""Find substantial, exactly repeated AST code blocks as review hints."""

from __future__ import annotations

import hashlib
import os
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import mapped_or_read
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files

_MAX_FILES = 10_000
_MAX_FINDINGS = 200
_MAX_CANDIDATE_BLOCKS = 250_000
_MIN_BODY_LINES = 5
_MIN_BODY_TOKENS = 25
_FUNCTION_NODES = {
    "function_definition", "function_declaration", "function_item", "method_declaration",
    "method", "arrow_function", "function_expression", "function", "constructor_declaration",
}
_COMMENT_NODES = {"comment", "line_comment", "block_comment"}
_BODY_NODES = {"function_body", "block_body", "body_statement", "compound_statement", "statement_block", "block"}
_PARSE_CHUNK_BYTES = 64 * 1024


@contextmanager
def _mapped_source(path: Path):
    """Keep large source files mapped instead of copying them into a bytes object."""
    with path.open("rb") as stream:
        if os.fstat(stream.fileno()).st_size == 0:
            yield b""
            return
        with mapped_or_read(stream) as source:
            yield source


def _parse(parser: Parser, source):
    """Let tree-sitter request source chunks without materializing the whole file."""
    return parser.parse(
        lambda byte_offset, _point: source[byte_offset:byte_offset + _PARSE_CHUNK_BYTES]
    )


def _body_tokens(node, source: bytes) -> tuple[str, ...]:
    stack = [node]
    tokens: list[str] = []
    while stack:
        current = stack.pop()
        if current.type in _COMMENT_NODES:
            continue
        if current.child_count == 0:
            token = source[current.start_byte:current.end_byte].decode("utf-8", errors="replace")
            if token.strip():
                tokens.append(token)
        else:
            stack.extend(reversed(current.children))
    return tuple(tokens)


def _block_candidates(node, source: bytes):
    """Yield substantial blocks and bounded consecutive statement windows."""
    whole = _body_tokens(node, source)
    if whole:
        yield whole, node.start_point.row, node.end_point.row
    children = [child for child in node.named_children if child.type not in _COMMENT_NODES]
    for start in range(len(children)):
        tokens: list[str] = []
        for end in range(start, min(start + 8, len(children))):
            tokens.extend(_body_tokens(children[end], source))
            if (
                len(tokens) >= _MIN_BODY_TOKENS
                and children[end].end_point.row - children[start].start_point.row + 1 >= _MIN_BODY_LINES
            ):
                yield tuple(tokens), children[start].start_point.row, children[end].end_point.row
                break


def find_duplicate_code_blocks(repo_path: Path) -> dict:
    repo = Path(repo_path).resolve()
    skipped: list[str] = []
    checked_languages: set[str] = set()
    parser_by_extension: dict[str, Parser] = {}
    bodies: dict[str, list[tuple[str, int, int]]] = defaultdict(list)
    total_files = 0
    total_candidates = 0

    for path in _iter_source_files(repo):
        language_info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
        if language_info is None:
            continue
        if total_files >= _MAX_FILES:
            skipped.append(f"duplicate-code review reached its {_MAX_FILES}-file cap")
            break
        total_files += 1
        language, grammar = language_info
        checked_languages.add(language)
        extension = path.suffix.lower()
        parser = parser_by_extension.get(extension)
        if parser is None:
            parser = parser_by_extension[extension] = Parser(grammar)
        relative = path.relative_to(repo).as_posix()
        file_bodies: list[tuple[str, str, int, int]] = []
        try:
            with _mapped_source(path) as source:
                tree = _parse(parser, source)
                if tree.root_node.has_error:
                    skipped.append(f"{relative}: syntax errors prevent duplicate-block analysis")
                    continue
                stack = [tree.root_node]
                while stack:
                    node = stack.pop()
                    body = None
                    if node.type in _FUNCTION_NODES:
                        body = node.child_by_field_name("body")
                        if body is None:
                            body = next((child for child in node.named_children if child.type in _BODY_NODES), None)
                        if body is not None and body.type in _BODY_NODES:
                            body = None  # The body node is visited directly below.
                    elif node.type in _BODY_NODES:
                        body = node
                    if body is not None:
                        for tokens, start_row, end_row in _block_candidates(body, source):
                            total_candidates += 1
                            if total_candidates > _MAX_CANDIDATE_BLOCKS:
                                skipped.append(f"duplicate-code block inventory reached its {_MAX_CANDIDATE_BLOCKS}-block cap")
                                break
                            if len(tokens) >= _MIN_BODY_TOKENS and end_row - start_row + 1 >= _MIN_BODY_LINES:
                                fingerprint = hashlib.sha256("\x1f".join(tokens).encode("utf-8")).hexdigest()
                                file_bodies.append((fingerprint, relative, start_row + 1, end_row + 1))
                    if total_candidates > _MAX_CANDIDATE_BLOCKS:
                        break
                    stack.extend(reversed(node.named_children))
                if total_candidates > _MAX_CANDIDATE_BLOCKS:
                    break
            for fingerprint, file_path, start_line, end_line in file_bodies:
                bodies[fingerprint].append((file_path, start_line, end_line))
        except (OSError, ValueError):
            skipped.append(f"{relative}: source changed or could not be read during duplicate-block analysis")
            continue

    findings: list[dict] = []
    matched_pairs: dict[tuple[str, str], tuple[int, int]] = {}
    for matches in bodies.values():
        unique = sorted(set(matches))
        if len(unique) < 2:
            continue
        first = unique[0]
        for duplicate in unique[1:]:
            if duplicate[:2] != first[:2]:
                pair = (duplicate[0], first[0])
                candidate = (duplicate[1], first[1])
                previous = matched_pairs.get(pair)
                if previous is None or candidate < previous:
                    matched_pairs[pair] = candidate

    for (path, first_path), (line, first_line) in sorted(matched_pairs.items()):
        findings.append({
            "tool": "duplicate_code",
            "rule_id": "repeated-code-block",
            "severity": "minor",
            "type": "code_smell",
            "path": path,
            "line": line,
            "message": (
                f"This code block matches {first_path}:{first_line}; consider whether the shared logic "
                "should be maintained in one place."
            ),
            "hint": True,
        })
        if len(findings) >= _MAX_FINDINGS:
            skipped.append(f"duplicate-code results capped at {_MAX_FINDINGS} findings")
            break

    return {
        "checked": True,
        "findings": sorted(findings, key=lambda finding: (finding["path"], finding["line"])),
        "tools_skipped": skipped[:100],
        "languages_checked": sorted(checked_languages),
    }
