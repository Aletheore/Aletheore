"""Hostile-source indicators that hide code from a human reviewer, for every supported language.

Pure Python, no tools, no network. Checks each source and build file for:
  - Trojan Source bidirectional controls (CVE-2021-42574): code that renders differently from how it executes
  - Unicode tag characters: invisible text used to smuggle instructions or data past review
  - invisible characters inside identifiers or words (zero-width, soft hyphen, hangul fillers)
  - mixed-script identifiers (CVE-2021-42694): a Cyrillic or Greek letter standing in for a Latin one
  - NUL bytes in text source, which truncate some parsers and editors
  - long whitespace runs that push code off the visible edge of a line
It does not honor the repository's own ignored_paths, because a hostile repository controls that file.
"""

from __future__ import annotations

import bisect
import os
import re
from pathlib import Path

from aletheore.safe_io import record_unreadable

_MAX_FILES = 200_000
_MAX_BYTES = 8 * 1024 * 1024
_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".tox", "target", ".gradle", "Pods", "DerivedData"}
_PER_FILE_RULE_CAP = 5

_CODE_EXTENSIONS = {
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx", ".cs", ".go", ".java", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts",
    ".kt", ".kts", ".php", ".phtml", ".py", ".pyi", ".rb", ".rake", ".gemspec", ".rs", ".swift", ".sh", ".bash", ".zsh", ".ps1", ".gradle", ".cmake",
    ".mk", ".pl", ".lua", ".sql", ".m", ".mm", ".razor", ".cshtml", ".vue", ".svelte",
}
_DATA_EXTENSIONS = {".json", ".yml", ".yaml", ".toml", ".xml", ".csproj", ".props", ".targets", ".properties", ".ini", ".cfg", ".conf", ".env"}
_CODE_NAMES = {"makefile", "dockerfile", "gemfile", "rakefile", "podfile", "jenkinsfile", "cmakelists.txt", "build.gradle", "package.swift"}

# Written as escapes: the literal characters would make this file itself a Trojan Source finding.
_BIDI = re.compile("[\u202a-\u202e\u2066-\u2069]")
_TAGS = re.compile("[\U000e0000-\U000e007f]")
_INVISIBLE = re.compile("[\u200b-\u200d\u2060\u2062-\u2064\u180e\u00ad\u115f\u1160\u3164\uffa0]")
_NONASCII_WORD = re.compile(r"\w*[^\x00-\x7f]\w*")
_PADDING = re.compile(r"(?<![ \t])[ \t]{200,}+\S")  # one start per run, so it stays linear
_WORD_ASCII = re.compile(r"[A-Za-z0-9_]")
# Cyrillic and Greek letters that are visually indistinguishable from a Latin letter. Letters such as the Greek mu in
# "\u03bcs" (microseconds) or pi are real symbols and are not look-alikes, so a token holding only those is fine.
_CONFUSABLES = set(
    "\u0430\u0441\u0435\u043e\u0440\u0445\u0443\u0456\u0458\u0455\u0501\u051b\u051d\u04bb\u0475\u04cf"
    "\u0410\u0412\u0415\u041a\u041c\u041d\u041e\u0420\u0421\u0422\u0423\u0425\u0406\u0408\u0405"
    "\u03bf\u03bd\u03b1\u03b9\u03c1\u03c4\u03c5"
    "\u0391\u0392\u0395\u0396\u0397\u0399\u039a\u039c\u039d\u039f\u03a1\u03a4\u03a5\u03a7"
)
_ASCII_LETTER = re.compile(r"[A-Za-z]")
_MINIFIED_LINE = 500


class _Lines:
    """Line boundaries computed once, so many hits on one huge line cost a bisect each instead of a rescan of the text."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.newlines = [m.start() for m in re.finditer("\n", text)]

    def line(self, offset: int) -> int:
        return bisect.bisect_left(self.newlines, offset) + 1

    def length(self, offset: int) -> int:
        index = bisect.bisect_left(self.newlines, offset)
        start = self.newlines[index - 1] + 1 if index else 0
        end = self.newlines[index] if index < len(self.newlines) else len(self.text)
        return end - start


_NONASCII_CHAR = re.compile(r"[^\x00-\x7f]")
_WORD_CHAR = re.compile(r"\w")
_MAX_TOKEN = 128  # identifiers are short; a longer run of word characters is data, not a name
_MAX_HITS_PER_RULE = 5000  # a file with more hits than this is already flagged; counting them all only costs time


def _finding(path: str, line: int, rule: str, message: str, confidence: str, cwe: str, fix: str) -> dict:
    return {
        "tool": "source_integrity", "rule_id": f"source-integrity-{rule}",
        "severity": "critical" if confidence == "HIGH" else "major", "type": "security", "category": "supply-chain",
        "confidence": confidence, "cwe": cwe, "path": path, "line": line, "message": message, "hint": False,
        "payload_signatures": [], "fix": fix,
    }


def _limit(path: str, line: int, message: str) -> dict:
    return {**_finding(path, line, "limit", message, "LOW", "CWE-1050", "Review the file manually, or split it."),
            "severity": "minor", "hint": True}


def _is_candidate(name: str) -> tuple[bool, bool]:
    lower = name.lower()
    suffix = os.path.splitext(lower)[1]
    if suffix in _CODE_EXTENSIONS or lower in _CODE_NAMES:
        return True, True
    if suffix in _DATA_EXTENSIONS:
        return True, False
    return False, False


def analyze_text(path: str, text: str, is_code: bool) -> list[dict]:
    findings: list[dict] = []
    located = _Lines(text)

    def add(rule: str, offsets: list[int], message: str, confidence: str, cwe: str, fix: str) -> None:
        lines: list[int] = []
        for offset in offsets[:_MAX_HITS_PER_RULE]:
            line = located.line(offset)
            if line not in lines:
                lines.append(line)
            if len(lines) >= _PER_FILE_RULE_CAP:
                break
        for line in lines:
            findings.append(_finding(path, line, rule, message, confidence, cwe, fix))

    bidi = [m.start() for _, m in zip(range(_MAX_HITS_PER_RULE), _BIDI.finditer(text))]
    for confidence, group in (("HIGH" if is_code else "MEDIUM", [o for o in bidi if located.length(o) <= _MINIFIED_LINE]),
                              ("MEDIUM", [o for o in bidi if located.length(o) > _MINIFIED_LINE])):
        if group:
            add("bidi-control", group,
                "Bidirectional control characters make this code render differently from how it runs (Trojan Source).",
                confidence, "CWE-1007", "Remove the bidirectional control characters.")
    tags = [m.start() for _, m in zip(range(_MAX_HITS_PER_RULE), _TAGS.finditer(text))]
    if tags:
        add("tag-characters", tags, "Invisible Unicode tag characters are present; they can smuggle hidden instructions or data past review.",
            "HIGH", "CWE-1007", "Remove the tag characters.")
    invisible = []
    for match in _INVISIBLE.finditer(text):
        start = match.start()
        before = text[start - 1] if start else ""
        after = text[start + 1] if start + 1 < len(text) else ""
        if (before and _WORD_ASCII.match(before)) or (after and _WORD_ASCII.match(after)):
            invisible.append(start)
    if invisible:
        add("invisible-character", invisible, "An invisible character sits inside an identifier or word, so two names that look the same differ.",
            "MEDIUM", "CWE-1007", "Remove the invisible character.")
    mixed = []
    covered = -1
    examined = 0
    exhausted = None
    for found in _NONASCII_CHAR.finditer(text):
        position = found.start()
        if position < covered or not _WORD_CHAR.match(found.group()):
            continue  # inside an examined token, or punctuation or an emoji, which is not part of a name
        examined += 1
        if examined > _MAX_HITS_PER_RULE * 4:
            exhausted = position
            break
        left = position
        while left > 0 and position - left < _MAX_TOKEN and _WORD_CHAR.match(text[left - 1]):
            left -= 1
        right = position + 1
        while right < len(text) and right - position < _MAX_TOKEN and _WORD_CHAR.match(text[right]):
            right += 1
        covered = right
        token = text[left:right]
        if _ASCII_LETTER.search(token) and any(ch in _CONFUSABLES for ch in token):
            mixed.append(left)
    if exhausted is not None:
        findings.append(_limit(path, located.line(exhausted), "This file has more non-ASCII words than the scanner examines; "
                               "review the rest for look-alike letters by hand."))
    if mixed:
        add("mixed-script-identifier", mixed, "An identifier mixes Latin letters with look-alike Cyrillic or Greek letters (homoglyph attack).",
            "MEDIUM", "CWE-1007", "Rewrite the identifier with a single script.")
    if is_code and "\x00" in text:
        add("nul-byte", [text.index("\x00")], "A NUL byte inside text source can truncate the file for parsers and editors that stop at it.",
            "MEDIUM", "CWE-158", "Remove the NUL bytes or confirm the file is meant to be binary.")
    padding = [m.start() for _, m in zip(range(_MAX_HITS_PER_RULE), _PADDING.finditer(text))] if is_code else []
    if padding:
        add("whitespace-padding", padding, "Code follows a very long run of whitespace, which pushes it off the visible edge of the line.",
            "MEDIUM", "CWE-1007", "Put the code on its own line or remove the padding.")
    return findings


def check_source_integrity(repo_path: Path) -> dict:
    root = Path(repo_path).resolve()
    root_text = str(root)
    findings: list[dict] = []
    files_seen = 0
    truncated = False
    cut: list[str] = []
    for current, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        prefix = "" if current == root_text else current[len(root_text) + 1:].replace(os.sep, "/") + "/"
        for name in sorted(names):
            candidate, is_code = _is_candidate(name)
            if not candidate:
                continue
            path = Path(current) / name
            if path.is_symlink():
                continue
            files_seen += 1
            if files_seen > _MAX_FILES:
                truncated = True
                break
            try:
                with path.open("rb") as handle:
                    raw = handle.read(_MAX_BYTES + 1)
            except OSError:
                record_unreadable(path, "source integrity scan could not read the file")
                continue
            if len(raw) > _MAX_BYTES:
                cut.append(prefix + name)
            findings.extend(analyze_text(prefix + name, raw[:_MAX_BYTES].decode("utf-8", errors="replace"), is_code))
        else:
            continue
        break
    result = {"checked": True, "reason": None, "findings": findings, "files_scanned": files_seen}
    notes = [f"source_integrity: stopped after {_MAX_FILES} candidate files"] if truncated else []
    if cut:
        notes.append(f"source_integrity: only the start of {len(cut)} oversized file(s) was examined, including {cut[0]}")
    if notes:
        result["tools_skipped"] = notes
    return result
