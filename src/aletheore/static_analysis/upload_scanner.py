"""Low-confidence file-upload validation hints for mapped route handlers."""

from __future__ import annotations

import re
from pathlib import Path

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.openapi_contract_scanner import (
    _HANDLER_DECLARATIONS,
    _handler_body,
)

_MAX_ENDPOINTS = 500

_UPLOAD_SIGNAL = {
    "python": re.compile(r"\b(?:UploadFile|FileStorage)\b|\b(?:request|req)\.files\b", re.I),
    "javascript": re.compile(r"\b(?:req|request)\.files?\b|\bmulter\b", re.I),
    "typescript": re.compile(r"\b(?:req|request)\.files?\b|\bmulter\b", re.I),
    "go": re.compile(r"\b(?:FormFile|MultipartReader)\s*\(|\bmultipart\.File\b", re.I),
    "rust": re.compile(r"\b(?:Multipart|Field)\b|\.next_field\s*\(", re.I),
    "java": re.compile(r"\bMultipartFile\b|\bgetPart\s*\(", re.I),
    "kotlin": re.compile(r"\bMultipartFile\b|\bgetPart\s*\(", re.I),
    "ruby": re.compile(r"\bUploadedFile\b|\bparams\s*\[[^\]]*(?:file|upload)", re.I),
    "php": re.compile(r"\$_FILES\b"),
    "c": re.compile(r"\b(?:multipart|uploaded_file|upload_file)\b", re.I),
    "cpp": re.compile(r"(?:multipart|uploaded_file|upload_file)", re.I),
    "csharp": re.compile(r"\bIFormFile\b|\bRequest\.Form\.Files\b|\bHttpPostedFile\b", re.I),
    "swift": re.compile(r"\b(?:HTTPFile|Multipart)\b|\breq\.content\b", re.I),
}
_STORE_SIGNAL = {
    "python": re.compile(r"\.save\s*\(|\.write\s*\(|\bopen\s*\(", re.I),
    "javascript": re.compile(r"fs\.(?:writeFile|createWriteStream)|\.mv\s*\(|\.write\s*\(", re.I),
    "typescript": re.compile(r"fs\.(?:writeFile|createWriteStream)|\.mv\s*\(|\.write\s*\(", re.I),
    "go": re.compile(r"\bos\.(?:Create|WriteFile)\s*\(|\bio\.Copy\s*\(", re.I),
    "rust": re.compile(r"(?:File::create|fs::write|std::fs::write|tokio::fs::write|\.persist)\s*\(", re.I),
    "java": re.compile(r"\.transferTo\s*\(|\b(?:FileOutputStream|Files\.copy)\s*\(", re.I),
    "kotlin": re.compile(r"\.transferTo\s*\(|\b(?:FileOutputStream|Files\.copy)\s*\(", re.I),
    "ruby": re.compile(r"\bFile\.(?:open|write)\s*\(|FileUtils\.(?:mv|cp)\s*\(|\.write\s*\(", re.I),
    "php": re.compile(r"\b(?:move_uploaded_file|file_put_contents|fopen)\s*\(", re.I),
    "c": re.compile(r"\b(?:fopen|fwrite|open|write)\s*\(", re.I),
    "cpp": re.compile(r"\b(?:ofstream\s+[A-Za-z_]\w*|fopen|fwrite|open|write)\s*\(|\.write\s*\(", re.I),
    "csharp": re.compile(r"\b(?:CopyTo(?:Async)?|SaveAs|WriteAllBytes|Create)\s*\(", re.I),
    "swift": re.compile(r"FileManager\.default\.|FileHandle\b|\.write\s*\(", re.I),
}
_VALIDATION_SIGNALS = {
    "type": re.compile(
        r"\b(?:if|unless|guard)\b(?=[^\r\n;{}]{0,256}(?:content.?type|mime.?type|"
        r"file.?extension|\bfile\s*(?:\.|->)\s*type|\$_FILES\s*\[))"
        r"[^\r\n;{}]{0,256}(?:"
        r"\b(?:allowed|valid|supported|permitted)\w*\s*(?:\.\s*(?:contains|includes|include)\??\s*\(|\s*\[)"
        r"|\b(?:in_array|allowed_?type|is_allowed_type)\s*\("
        r"|(?:content.?type|mime.?type|file.?extension)\s*(?:not\s+in|in|===?|!==?)\s*(?:"
        r"allowed|valid|supported|['\"]))",
        re.I,
    ),
    "size": re.compile(
        r"\b(?:if|unless|guard)\b[^\r\n;{}]{0,256}(?:"
        r"(?:(?:\.|\b)(?:size|length|count)\b(?:[\"']?\s*\])?|\bgetSize\s*\(\)|"
        r"\b(?:file|upload|content)[\w]*_(?:size|length)\b)\s*(?:>=|<=|>|<)\s*[\w.]+"
        r"|[\w.]+\s*(?:>=|<=|>|<)\s*(?:(?:\.|\b)(?:size|length|count)\b|"
        r"\bgetSize\s*\(\)|(?:\b(?:size|length|count)\b(?:[\"']?\s*\])?)|"
        r"\b(?:file|upload|content)[\w]*_(?:size|length)\b))",
        re.I,
    ),
    "filename": re.compile(
        r"\bsecure_filename\s*\(|\bbasename\s*\(|\bfilepath\.Base\s*\(|"
        r"\.getFileName\b|\bPath\.GetFileName\s*\(|"
        r"\b(?:Paths|Path)\.get\([^()\n]{0,256}\)\.fileName\b|"
        r"\blastPathComponent\b|\b(?:sanitize|safe)\w*name\s*\(",
        re.I,
    ),
}
_UPLOAD_ROUTE = re.compile(r"upload|file|attachment|import", re.I)
_FILENAME_ASSIGNMENT = re.compile(
    r"(?:(?:let|var|const|final|auto|val)\s+|[A-Za-z_$][\w.$<>?*]*\s+)?"
    r"(?P<name>[A-Za-z_$][\w$]*)\s*(?::[^=]+)?\s*(?::=|=(?!=))\s*[^;\n]*$",
    re.I,
)


def _without_comments(language: str, text: str) -> str:
    """Mask source comments so prose cannot stand in for upload validation."""
    hash_comments = language in {"python", "ruby", "php"}
    block_comments = language not in {"python", "ruby"}
    output = list(text)
    index = 0
    quote = ""
    while index < len(text):
        if quote:
            if text[index] == "\\":
                index += 2
                continue
            if text.startswith(quote, index):
                index += len(quote)
                quote = ""
                continue
            index += 1
            continue
        if text.startswith("\"\"\"", index) or text.startswith("'''", index):
            quote = text[index:index + 3]
            index += 3
            continue
        if text[index] in {"'", '"', "`"}:
            quote = text[index]
            index += 1
            continue
        line_comment = (hash_comments and text[index] == "#") or text.startswith("//", index)
        block_comment = block_comments and text.startswith("/*", index)
        if line_comment:
            end = text.find("\n", index)
            end = len(text) if end < 0 else end
            for position in range(index, end):
                output[position] = " "
            index = end
            continue
        if block_comment:
            end = text.find("*/", index + 2)
            end = len(text) if end < 0 else end + 2
            for position in range(index, end):
                if output[position] != "\n":
                    output[position] = " "
            index = end
            continue
        index += 1
    return "".join(output)


def _store_call_end(text: str, start: int, match_end: int) -> int:
    """Include the first storage call's arguments without scanning later code."""
    opening = text.find("(", start, min(len(text), match_end + 128))
    if opening < 0:
        return match_end
    depth = 0
    quote = ""
    escaped = False
    for index in range(opening, len(text)):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
        elif char in {"'", '"', "`"}:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index + 1
    return match_end


def _filename_validation_reaches_storage(
    language: str,
    body: str,
    storage_start: int,
    storage_end: int,
) -> bool:
    """Require a recognized filename sanitizer to reach the storage call."""
    sanitizer = _VALIDATION_SIGNALS["filename"]
    storage_call = _without_comments(language, body[storage_start:storage_end])
    if sanitizer.search(storage_call):
        return True

    prefix = _without_comments(language, body[:storage_start])
    for match in sanitizer.finditer(prefix):
        statement_start = max(
            prefix.rfind("\n", 0, match.start()),
            prefix.rfind(";", 0, match.start()),
            prefix.rfind("{", 0, match.start()),
            prefix.rfind("}", 0, match.start()),
        ) + 1
        statement_end = prefix.find("\n", match.end())
        semicolon_end = prefix.find(";", match.end())
        ends = [end for end in (statement_end, semicolon_end) if end >= 0]
        if ends:
            statement_end = min(ends)
        else:
            statement_end = len(prefix)
        statement = prefix[statement_start:statement_end]
        assignment = _FILENAME_ASSIGNMENT.search(statement)
        if assignment is None:
            continue
        identifier = assignment.group("name")
        between = _without_comments(language, body[statement_end:storage_start])
        if re.search(
            rf"(?<![\w$]){re.escape(identifier)}(?![\w$])"
            r"\s*(?::[^=;\n]+)?\s*(?::=|=(?!=))",
            between,
        ):
            continue
        name = re.escape(identifier)
        if re.search(
            rf"(?:\(|,)\s*(?:[A-Za-z_$][\w$]*\s*:\s*)?{name}\s*(?=,|\))",
            storage_call,
        ):
            return True
    return False


def check_upload_handling(repo_path: Path, endpoints: list[dict]) -> dict:
    """Flag mapped upload handlers for review when common validation is unclear.

    Signals are lexical. Presence of a validation word does not prove an
    effective check, and absence does not prove that shared middleware or
    storage policy is missing.
    """
    root = Path(repo_path).resolve()
    findings: list[dict] = []
    skipped: list[str] = []
    for endpoint in endpoints[:_MAX_ENDPOINTS]:
        if endpoint.get("unresolved"):
            continue
        route = endpoint.get("path")
        file_name = endpoint.get("file")
        handler = endpoint.get("handler")
        if not isinstance(route, str) or not isinstance(file_name, str):
            continue
        if not _UPLOAD_ROUTE.search(f"{route} {handler or ''}"):
            continue
        candidate = root / file_name
        if candidate.is_symlink():
            skipped.append(f"{file_name}: upload handler path is a symlink")
            continue
        source_path = candidate.resolve()
        if not source_path.is_relative_to(root):
            skipped.append(f"{file_name}: upload handler path is outside the repository")
            continue
        language_info = LANGUAGE_BY_EXTENSION.get(source_path.suffix.lower())
        if language_info is None:
            skipped.append(f"{file_name}: upload handler language is not supported")
            continue
        language = language_info[0]
        text = read_text_or_none(source_path, encoding="utf-8", errors="strict")
        body = _handler_body(language, text, handler) if text is not None else None
        if body is None:
            skipped.append(f"{file_name}: handler body could not be isolated for upload review")
            continue
        body_offset = text.find(body)
        handler_name = re.split(r"[.:#]", str(handler).strip())[-1]
        declaration_pattern = _HANDLER_DECLARATIONS.get(language)
        declaration = (
            re.search(declaration_pattern.replace("{name}", re.escape(handler_name)), text)
            if declaration_pattern else None
        )
        declaration_context = ""
        if declaration is not None and body_offset >= declaration.start():
            body_offset = text.find(body, declaration.start())
            if body_offset >= declaration.start() and body_offset - declaration.start() <= 2048:
                declaration_context = text[declaration.start():body_offset]
        context = declaration_context + body
        upload_signal = _UPLOAD_SIGNAL.get(language)
        store_signal = _STORE_SIGNAL.get(language)
        if not upload_signal or not store_signal or not upload_signal.search(context) or not store_signal.search(body):
            continue
        store_match = store_signal.search(body)
        assert store_match is not None  # checked above
        before_storage = _without_comments(language, declaration_context + body[:store_match.start()])
        storage_end = _store_call_end(body, store_match.start(), store_match.end())
        missing = [
            name for name in ("type", "size")
            if not _VALIDATION_SIGNALS[name].search(before_storage)
        ]
        if not _filename_validation_reaches_storage(language, body, store_match.start(), storage_end):
            missing.append("filename")
        if not missing:
            continue
        line = endpoint.get("line", 1)
        if body_offset >= 0:
            line = text.count("\n", 0, body_offset + store_match.start()) + 1
        missing_text = ", ".join(missing)
        findings.append({
            "tool": "upload_hints",
            "rule_id": "upload-storage-validation-review",
            "severity": "minor",
            "type": "security",
            "path": file_name,
            "line": line,
            "message": (
                f"Mapped upload handler stores an uploaded file; no recognizable {missing_text} "
                "validation signal was found in the handler. Verify content type, size, filename "
                "and storage outside the web root; this static hint cannot confirm runtime policy."
            ),
            "hint": True,
        })
        if len(findings) >= _MAX_ENDPOINTS:
            skipped.append(f"upload hints reached their {_MAX_ENDPOINTS}-finding cap")
            break
    if len(endpoints) > _MAX_ENDPOINTS:
        skipped.append(f"upload review was capped at {_MAX_ENDPOINTS} mapped routes")
    return {"checked": True, "findings": findings, "tools_skipped": skipped[:100]}
