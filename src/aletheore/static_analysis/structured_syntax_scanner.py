"""Bounded syntax validation for GraphQL and HCL/Terraform documents."""

from __future__ import annotations

import json
from pathlib import Path

import tree_sitter_hcl as tshcl
from graphql import GraphQLError, parse as parse_graphql
from tree_sitter import Language, Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files

_MAX_FILES = 2_000
_MAX_FILE_BYTES = 1 * 1024 * 1024
_MAX_TOTAL_BYTES = 16 * 1024 * 1024
_MAX_GRAPHQL_TOKENS = 50_000
_GRAMMARS = {"hcl": (Language(tshcl.language()), {".tf", ".tfvars", ".hcl"})}
_GRAPHQL_EXTENSIONS = {".graphql", ".graphqls", ".gql"}
_TERRAFORM_JSON_SUFFIXES = (".tf.json", ".tfvars.json")


def _first_syntax_error(root):
    stack = [root]
    while stack:
        node = stack.pop()
        if node.is_error or node.is_missing:
            return node
        stack.extend(reversed(node.children))
    return root


def check_structured_syntax(repo_path: Path) -> dict:
    """Report parser errors and bounded-input omissions without making claims
    about vulnerability. Uses tree-sitter grammars for GraphQL SDL/documents
    and HCL2 (including Terraform files); no user configuration is evaluated.
    """
    root = Path(repo_path).resolve()
    parsers = {
        name: Parser(grammar)
        for name, (grammar, _extensions) in _GRAMMARS.items()
    }
    extensions = {
        extension: name
        for name, (_grammar, names) in _GRAMMARS.items()
        for extension in names
    }
    skipped: list[str] = []
    scanned = total_bytes = documents_seen = 0
    for path in _iter_source_files(root):
        parser_name = extensions.get(path.suffix.lower())
        if parser_name is None and path.suffix.lower() in _GRAPHQL_EXTENSIONS:
            parser_name = "graphql"
        if parser_name is None and path.name.lower().endswith(_TERRAFORM_JSON_SUFFIXES):
            parser_name = "terraform-json"
        if parser_name is None:
            continue
        documents_seen += 1
        relative = path.relative_to(root).as_posix()
        if documents_seen > _MAX_FILES:
            skipped.append(f"structured syntax scan reached its {_MAX_FILES}-file limit")
            break
        try:
            size = path.stat().st_size
        except OSError as exc:
            skipped.append(f"{relative}: could not stat structured document ({type(exc).__name__})")
            continue
        if size > _MAX_FILE_BYTES:
            skipped.append(f"{relative}: exceeds structured document size limit ({_MAX_FILE_BYTES} bytes)")
            continue
        if total_bytes + size > _MAX_TOTAL_BYTES:
            skipped.append(f"{relative}: structured document scan reached its {_MAX_TOTAL_BYTES}-byte limit")
            break
        source = read_bytes_or_none(path, max_bytes=_MAX_FILE_BYTES)
        if source is None:
            skipped.append(f"{relative}: could not read structured document within size limit")
            continue
        scanned += 1
        total_bytes += size
        if parser_name == "terraform-json":
            try:
                json.loads(source)
            except json.JSONDecodeError as exc:
                skipped.append(
                    f"{relative}: invalid TERRAFORM JSON syntax at line {exc.lineno}, column {exc.colno}"
                )
            except (UnicodeDecodeError, RecursionError) as exc:
                skipped.append(f"{relative}: Terraform JSON parser failed ({type(exc).__name__})")
            continue
        if parser_name == "graphql":
            try:
                parse_graphql(source.decode("utf-8"), max_tokens=_MAX_GRAPHQL_TOKENS)
            except GraphQLError as exc:
                locations = exc.locations or []
                if "Parsing aborted" in exc.message:
                    skipped.append(f"{relative}: GraphQL parser stopped ({exc.message})")
                elif locations:
                    location = locations[0]
                    skipped.append(
                        f"{relative}: invalid GRAPHQL syntax at line {location.line}, column {location.column}"
                    )
                else:
                    skipped.append(f"{relative}: GraphQL parser stopped ({exc.message})")
            except (UnicodeDecodeError, RecursionError) as exc:
                skipped.append(f"{relative}: GraphQL parser failed ({type(exc).__name__})")
            continue
        try:
            tree = parsers[parser_name].parse(source)
        except Exception as exc:  # noqa: BLE001 - one bad document must not abort other validators
            skipped.append(f"{relative}: {parser_name} parser failed ({type(exc).__name__})")
            continue
        if tree.root_node.has_error:
            error = _first_syntax_error(tree.root_node)
            row, column = error.start_point
            skipped.append(f"{relative}: invalid {parser_name.upper()} syntax at line {row + 1}, column {column + 1}")

    return {
        "checked": True,
        "findings": [],
        "files_scanned": scanned,
        "bytes_scanned": total_bytes,
        "tools_skipped": skipped[:100],
    }
