"""Resource-bounded YAML loading for untrusted repository documents."""

from __future__ import annotations

from pathlib import Path
from typing import TextIO

import yaml
from yaml.events import AliasEvent, MappingEndEvent, MappingStartEvent, SequenceEndEvent, SequenceStartEvent
from yaml.nodes import MappingNode, Node, SequenceNode

MAX_YAML_EVENTS = 100_000
MAX_YAML_DEPTH = 256
MAX_YAML_ALIASES = 10_000
MAX_EXPANDED_YAML_NODES = 100_000


class YamlBudgetError(yaml.YAMLError):
    """A YAML document exceeded a parser resource budget."""


def _check_source(source: str | bytes | TextIO) -> str | bytes | TextIO:
    if isinstance(source, bytes):
        return source
    if not isinstance(source, str):
        if not source.seekable():
            raise YamlBudgetError("YAML stream must support seeking for bounded validation")
        return source
    text = source
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise YamlBudgetError("YAML document contains invalid Unicode text") from exc
    return text


def _check_events(text: str | bytes | TextIO, loader: type[yaml.SafeLoader]) -> None:
    depth = event_count = aliases = 0
    try:
        for event in yaml.parse(text, Loader=loader):
            event_count += 1
            if event_count > MAX_YAML_EVENTS:
                raise YamlBudgetError(f"YAML document exceeds {MAX_YAML_EVENTS}-event limit")
            if isinstance(event, AliasEvent):
                aliases += 1
                if aliases > MAX_YAML_ALIASES:
                    raise YamlBudgetError(f"YAML document exceeds {MAX_YAML_ALIASES}-alias limit")
            elif isinstance(event, (MappingStartEvent, SequenceStartEvent)):
                depth += 1
                if depth > MAX_YAML_DEPTH:
                    raise YamlBudgetError(f"YAML nesting exceeds {MAX_YAML_DEPTH}-level limit")
            elif isinstance(event, (MappingEndEvent, SequenceEndEvent)):
                depth -= 1
    except RecursionError as exc:
        raise YamlBudgetError("YAML parser exceeded its recursion limit") from exc


def _validate_events(text: str | bytes | TextIO, loader: type[yaml.SafeLoader]) -> None:
    """Validate the same full stream that the loader will parse."""
    if not isinstance(text, (str, bytes)):
        text.seek(0)
    _check_events(text, loader)
    if not isinstance(text, (str, bytes)):
        text.seek(0)


def _validate_expansion(root: Node | None) -> None:
    """Reject cycles and alias graphs whose expanded tree would be too large."""
    if root is None:
        return
    active: set[int] = set()
    memo: dict[int, tuple[int, int]] = {}

    def visit(node: Node) -> tuple[int, int]:
        identity = id(node)
        if identity in active:
            raise YamlBudgetError("YAML document contains a recursive alias")
        if identity in memo:
            return memo[identity]
        active.add(identity)
        children = (
            [child for pair in node.value for child in pair]
            if isinstance(node, MappingNode)
            else node.value if isinstance(node, SequenceNode) else []
        )
        size = 1
        height = 1
        for child in children:
            child_size, child_height = visit(child)
            size += child_size
            height = max(height, child_height + 1)
            if size > MAX_EXPANDED_YAML_NODES:
                raise YamlBudgetError(
                    f"expanded YAML structure exceeds {MAX_EXPANDED_YAML_NODES}-node limit"
                )
            if height > MAX_YAML_DEPTH:
                raise YamlBudgetError(f"YAML nesting exceeds {MAX_YAML_DEPTH}-level limit")
        active.remove(identity)
        memo[identity] = (size, height)
        return size, height

    visit(root)


def safe_compose(source: str | bytes | TextIO, *, Loader: type[yaml.SafeLoader] = yaml.SafeLoader) -> Node | None:
    """Compose one safe YAML document while preserving source marks."""
    text = _check_source(source)
    _validate_events(text, Loader)
    loader = Loader(text)
    try:
        root = loader.get_single_node()
        _validate_expansion(root)
        return root
    except RecursionError as exc:
        raise YamlBudgetError("YAML parser exceeded its recursion limit") from exc
    finally:
        loader.dispose()


def safe_compose_file(path: str | Path, *, Loader: type[yaml.SafeLoader] = yaml.SafeLoader) -> Node | None:
    """Compose one YAML file from a seekable stream without a full text copy."""
    with Path(path).open("r", encoding="utf-8", errors="strict", newline=None) as source:
        return safe_compose(source, Loader=Loader)


def safe_load(source: str | bytes | TextIO, *, Loader: type[yaml.SafeLoader] = yaml.SafeLoader):
    """Load one safe YAML document within byte, depth, event and alias budgets."""
    root = safe_compose(source, Loader=Loader)
    if root is None:
        return None
    # Compose parsed and validated the node graph with the requested safe loader;
    # construct from that already-bounded graph instead of parsing it again.
    loader = Loader("")
    try:
        return loader.construct_document(root)
    finally:
        loader.dispose()


def safe_load_all(
    source: str | bytes | TextIO,
    *,
    Loader: type[yaml.SafeLoader] = yaml.SafeLoader,
) -> list:
    """Load all documents eagerly after applying aggregate resource budgets."""
    text = _check_source(source)
    _validate_events(text, Loader)
    loader = Loader(text)
    documents = []
    try:
        while loader.check_data():
            root = loader.get_node()
            _validate_expansion(root)
            documents.append(loader.construct_document(root) if root is not None else None)
        return documents
    except RecursionError as exc:
        raise YamlBudgetError("YAML parser exceeded its recursion limit") from exc
    finally:
        loader.dispose()


def safe_load_file(path: str | Path, *, Loader: type[yaml.SafeLoader] = yaml.SafeLoader):
    """Load a YAML file from a seekable stream without first reading all bytes."""
    with Path(path).open("r", encoding="utf-8", errors="strict", newline=None) as source:
        return safe_load(source, Loader=Loader)


def safe_load_all_file(path: str | Path, *, Loader: type[yaml.SafeLoader] = yaml.SafeLoader) -> list:
    """Load YAML documents from a seekable file stream without a full text copy."""
    with Path(path).open("r", encoding="utf-8", errors="strict", newline=None) as source:
        return safe_load_all(source, Loader=Loader)
