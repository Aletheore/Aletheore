"""Read configuration declaration *names* from common deployment formats.

No declared values, interpolation expressions or secret contents are emitted.
A declaration is not a resolved or observed runtime value.
"""
import re
from pathlib import Path

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.detect import _iter_source_files

_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DOTENV = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
_LIMIT = 2 * 1024 * 1024
_MAX_ENTRIES_PER_FILE = 20_000  # a YAML alias can make one mapping appear under many parents: the output is bounded, not the input


def _closing(text, quote, escapes=True):
    """Index after the first unescaped ``quote`` in ``text``, or -1. With ``escapes=False`` a backslash is literal."""
    escaped = False
    for position, char in enumerate(text):
        if escaped:
            escaped = False
        elif char == "\\" and escapes:
            escaped = True
        elif char == quote:
            return position + 1
    return -1


def _dotenv_names(text, shell=False):
    """Yield (line, name) for each assignment in a .env file.

    python-dotenv, dotenv and dotenvy let a quoted value span lines (a PEM key, for example). The lines
    inside it are part of the value, not assignments, and reporting them would put the value in the
    output. The value ends at the next line whose first unescaped quote is followed only by spaces or
    a comment. If that line has more after the quote (``LAST="y"`` after an unclosed ``BROKEN="x``),
    the quote is read as part of its own line, as before, so it cannot hide the next assignments.
    With ``shell`` (a .envrc), a backslash inside single quotes is literal, as in the shell, so
    ``'ends\\'`` is closed; .env parsers let ``\\'`` escape the quote.
    """
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        match = _DOTENV.match(line)
        if not match:
            continue
        yield index, match.group(1)
        value = line[match.end():].lstrip()
        quote = value[:1]
        escapes = not (shell and quote == "'")
        if quote not in {'"', "'"} or _closing(value[1:], quote, escapes) >= 0:
            continue
        for end in range(index, len(lines)):
            position = _closing(lines[end], quote, escapes)
            if position < 0:
                continue
            rest = lines[end][position:].strip()
            if not rest or rest.startswith("#"):
                index = end + 1
            break


def _unique(entries):
    """One entry per (name, line, format): an aliased node is one declaration however many places refer to it."""
    seen, out = set(), []
    for entry in entries:
        key = (entry["name"], entry["line"], entry["format"])
        if key not in seen:
            seen.add(key)
            out.append(entry)
            if len(out) >= _MAX_ENTRIES_PER_FILE:
                break
    return out


def _pairs(node):
    if isinstance(node, MappingNode):
        return [(k, v) for k, v in node.value if isinstance(k, ScalarNode)]
    return []


def _lookup(node, name):
    return next((value for key, value in _pairs(node) if key.value == name), None)


def _scalar_str(node):
    if not isinstance(node, ScalarNode) or node.tag == "tag:yaml.org,2002:null":
        return None
    return node.value


def _walk(node):
    # Alias graphs may contain cycles. Visit each YAML node at most once.
    stack, seen = [node], set()
    while stack:
        item = stack.pop()
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        yield item
        if isinstance(item, MappingNode):
            stack.extend(v for _, v in reversed(item.value))
        elif isinstance(item, SequenceNode):
            stack.extend(reversed(item.value))


def _entry(node, name, source, format_name):
    if not isinstance(name, str) or not _ENV_NAME.fullmatch(name):
        return None
    return {"name": name, "source": source, "line": node.start_mark.line + 1,
            "format": format_name, "evidence_type": "declared-config",
            "confidence": "matched" if format_name == "helm-values" else "exact"}


def _env_entries(node, source, format_name):
    """An env mapping or a list of NAME=value / {name: NAME} entries."""
    found = []
    for key, _ in _pairs(node):
        entry = _entry(key, key.value, source, format_name)
        if entry:
            found.append(entry)
    if isinstance(node, SequenceNode):
        for item in node.value:
            if isinstance(item, ScalarNode):
                name = item.value.split("=", 1)[0]
                entry = _entry(item, name, source, format_name)
            else:
                name = _lookup(item, "name")
                entry = _entry(name, name.value, source, format_name) if isinstance(name, ScalarNode) else None
            if entry:
                found.append(entry)
    return found


def _format(path):
    name = path.name.lower()
    parts = path.parts
    if name in {"docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"} or name.startswith(("docker-compose.", "compose.")) and name.endswith((".yml", ".yaml")):
        return "compose"
    if ".github" in parts:
        idx = parts.index(".github")
        if len(parts) > idx + 2 and parts[idx + 1] == "workflows" and path.suffix.lower() in {".yml", ".yaml"}:
            return "github-actions"
    if name in {"values.yaml", "values.yml"} or name.startswith("values-") and path.suffix.lower() in {".yml", ".yaml"}:
        return "helm-values"
    if path.suffix.lower() in {".yml", ".yaml"}:
        return "kubernetes"
    return None


def _yaml_entries(doc, source, format_name):
    found = []
    if format_name == "compose":
        services = _lookup(doc, "services")
        for _, service in _pairs(services):
            found.extend(_env_entries(_lookup(service, "environment"), source, format_name))
    elif format_name == "github-actions":
        # Workflow, job and step env mappings. Deliberately avoid arbitrary
        # nested "env" keys in action input or other non-environment data.
        found.extend(_env_entries(_lookup(doc, "env"), source, format_name))
        for _, job in _pairs(_lookup(doc, "jobs")):
            found.extend(_env_entries(_lookup(job, "env"), source, format_name))
            steps = _lookup(job, "steps")
            if isinstance(steps, SequenceNode):
                for step in steps.value:
                    found.extend(_env_entries(_lookup(step, "env"), source, format_name))
    elif format_name == "helm-values":
        # Values are a convention, not a rendered deployment. Only explicit
        # env/envVars maps or lists are evidence of a possible declaration.
        for node in _walk(doc):
            for key, value in _pairs(node):
                if key.value in {"env", "envVars", "extraEnv", "extraEnvVars"}:
                    found.extend(_env_entries(value, source, format_name))
    elif _lookup(doc, "apiVersion") is not None and _lookup(doc, "kind") is not None:
        # Containers can appear at different depths (Pod, Deployment, CronJob).
        for node in _walk(doc):
            for key, value in _pairs(node):
                if key.value in {"containers", "initContainers", "ephemeralContainers"} and isinstance(value, SequenceNode):
                    for container in value.value:
                        found.extend(_env_entries(_lookup(container, "env"), source, format_name))
    return found


def _unique_sites(found):
    seen, out = set(), []
    for entry in found:
        key = (entry["source"], entry["line"], entry["name"], entry["format"])
        if key not in seen:
            seen.add(key)
            out.append(entry)
    return out[:200_000]


def detect_declarations(repo_path, ignored_paths=None):
    found, skipped, definitions, references = [], [], [], []
    config_objects = set()
    for path in _iter_source_files(repo_path, ignored_paths):
        rel = path.relative_to(repo_path).as_posix()
        dotenv = path.name == ".env" or path.name.startswith(".env.") or path.name == "env.example"
        # direnv's .envrc is a shell script: only its assignment lines are read, and it is never run.
        fmt = "dotenv" if dotenv else "envrc" if path.name == ".envrc" else _format(Path(rel))
        if not fmt:
            continue
        try:
            if path.stat().st_size > _LIMIT:
                skipped.append({"path": rel, "reason": "file too large"})
                continue
            data = read_bytes_or_none(path)
        except OSError:
            data = None
        if data is None:
            skipped.append({"path": rel, "reason": "unreadable"})
            continue
        if fmt in {"dotenv", "envrc"}:
            for line_no, name in _dotenv_names(data.decode("utf-8", "replace"), shell=fmt == "envrc"):
                found.append({"name": name, "source": rel, "line": line_no,
                              "format": fmt, "evidence_type": "declared-config", "confidence": "exact"})
            continue
        try:
            docs = yaml.compose_all(data, Loader=yaml.SafeLoader)
            for doc in docs:
                found.extend(_unique(_yaml_entries(doc, rel, fmt)))
                if fmt == "kubernetes" and _lookup(doc, "apiVersion") is not None:
                    kind = _scalar_str(_lookup(doc, "kind")) or ""
                    meta = _lookup(doc, "metadata")
                    name_val = _scalar_str(_lookup(meta, "name"))
                    namespace = _scalar_str(_lookup(meta, "namespace")) or None
                    if kind in {"ConfigMap", "Secret"} and name_val:
                        config_objects.add((kind, name_val, namespace))
                        for section in ("data", "binaryData", "stringData"):
                            for key, _ in _pairs(_lookup(doc, section)):
                                definitions.append((kind, name_val, namespace, rel, key))
                    for node in _walk(doc):
                        for key, value in _pairs(node):
                            if key.value not in {"containers", "initContainers", "ephemeralContainers"} or not isinstance(value, SequenceNode):
                                continue
                            for container in value.value:
                                envfrom = _lookup(container, "envFrom")
                                if not isinstance(envfrom, SequenceNode):
                                    continue
                                for ref in envfrom.value:
                                    prefix = _scalar_str(_lookup(ref, "prefix")) or ""
                                    for field, target_kind in (("configMapRef", "ConfigMap"), ("secretRef", "Secret")):
                                        ref_name_val = _scalar_str(_lookup(_lookup(ref, field), "name"))
                                        if ref_name_val and len(references) < _MAX_ENTRIES_PER_FILE * 5:
                                            references.append((target_kind, ref_name_val, namespace, prefix, rel, ref))
        except (yaml.YAMLError, UnicodeError, RecursionError):
            # Never record parser messages: they may include secret values.
            skipped.append({"path": rel, "reason": "invalid or unsupported YAML"})
    unresolved = []
    defs_by_object = {}
    for def_kind, def_name, def_namespace, def_source, key in definitions:
        defs_by_object.setdefault((def_kind, def_name, def_namespace), []).append((def_source, key))
    for kind, name, namespace, prefix, rel, ref in references:
        matching_definition = (kind, name, namespace) in config_objects
        for def_source, key in defs_by_object.get((kind, name, namespace), ())[:_MAX_ENTRIES_PER_FILE]:
            entry = _entry(ref, prefix + key.value, rel, "kubernetes-envFrom")
            if entry:
                entry.update({"confidence": "matched", "definition_source": def_source,
                              "definition_line": key.start_mark.line + 1})
                found.append(entry)
        if not matching_definition:
            unresolved.append({"source": rel, "line": ref.start_mark.line + 1, "kind": kind, "name": name})
    found = _unique_sites(found)
    found.sort(key=lambda item: (item["source"], item["line"], item["name"]))
    skipped.sort(key=lambda item: (item["path"], item["reason"]))
    return {"declaration_sites": found, "declaration_coverage": {"formats": ["dotenv", "envrc", "compose", "kubernetes", "helm-values", "github-actions"],
            "skipped_files": skipped, "unresolved_env_from": sorted(unresolved, key=lambda x: (x["source"], x["line"], x["name"])), "limitations": "Declarations in supported, non-ignored files only; no interpolation, Helm rendering, resolved values or runtime observation; envFrom links use literal names and namespaces."}}


def join_configuration(reads, declarations):
    """Join by literal environment name; never infer that a value is effective."""
    by_name = {}
    for declaration in declarations:
        by_name.setdefault(declaration["name"], []).append({"source": declaration["source"], "line": declaration["line"]})
    names = sorted({r["name"] for r in reads if r["kind"] == "environment"})
    return [{"name": name, "declarations": by_name.get(name, []),
             "status": "declared" if name in by_name else "no declaration found"} for name in names]
