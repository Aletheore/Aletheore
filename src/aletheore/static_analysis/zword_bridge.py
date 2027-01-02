"""Decompiler deepening for suspicious committed binaries, using Zword (https://github.com/sai2fast/zword).

String signatures miss payloads that are never stored whole: a command XOR-decoded at run time, or assembled one
constant store at a time on the stack. Zword's pseudocode shows both shapes plainly, so this bridge

  1. decompiles the binary with `zword sweep-export` in a bounded, private subprocess,
  2. finds single-byte XOR/ADD/SUB decode loops over a data address and runs of constant stores into one buffer,
  3. recovers the hidden bytes deterministically (reading the original file, never executing it), and
  4. applies the same payload signatures to the recovered text.

The decision to report rests on the recovered bytes, never on the decompiler's opinion. When Zword is not
installed (set ALETHEORE_ZWORD or put `zword` on PATH) this step is skipped and the finding set is unchanged.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from aletheore.static_analysis.build_hook_scanner import payload_signatures

_TIMEOUT_SECONDS = 90
_MAX_PSEUDOCODE_BYTES = 8 * 1024 * 1024
_NATIVE_KINDS = {"elf", "pe", "macho"}
_TRIGGER_CAPS = {"process-exec", "dynamic-code", "injection", "persistence"}
_STRONG = {"download-and-run", "decode-and-run", "reverse-shell", "persistence"}

# `*(uint8_t*)(sp - 0x58 + v1) = *(uint8_t*)(v1 + 0x100000510) ^ 0x41;`
_DECODE_STORE = re.compile(
    r"\*\(u?int8_t\*\)\((?P<dest>[^;=]+?)\)\s*=\s*(?:\(u?int\d+_t\)\s*)?\*\(u?int8_t\*\)\((?P<src>[^;=]+?)\)\s*(?P<op>[\^+\-])\s*(?P<key>0x[0-9a-fA-F]+|\d+)\s*;"
)
# the same loop, but the XOR operand is not a literal: a key array indexed by the loop counter (multi-byte key)
_DECODE_STORE_KEYED = re.compile(r"\*\(u?int8_t\*\)\((?P<dest>[^;=]+?)\)\s*=\s*(?P<expr>[^;]*\^[^;]*);")
_OPERAND = re.compile(r"\*\(u?int8_t\*\)\((?P<inner>[^;]*?)\)(?=\s*(?:\^|$))")
_SRC_BASE = re.compile(r"(?:\b\w+\s*\+\s*(0x[0-9a-fA-F]+)|(0x[0-9a-fA-F]+)\s*\+\s*\b\w+)")
_BOUND = re.compile(r"if\s*\(\s*\w+\s*==\s*(0x[0-9a-fA-F]+|\d+)\s*\)\s*break")
# `*(uint32_t*)(sp - 0x40) = 0x6c727563;`
_CONST_STORE = re.compile(r"\*\((u?int(?P<bits>8|16|32|64)_t)\*\)\((?P<base>sp|\w+)\s*(?P<sign>[-+])\s*(?P<off>0x[0-9a-fA-F]+)\)\s*=\s*(?P<value>0x[0-9a-fA-F]+|\d+)\s*;")


# `local_58.field_9 = local_58.field_a = 0x74;` with `uint32_t field_8;` declared in the struct
_FIELD_CHAIN = re.compile(r"^[ \t]*((?:\w+\.field_[0-9a-fA-F]+\s*=\s*)+)(0x[0-9a-fA-F]+|\d+)\s*;", re.M)
_FIELD_REF = re.compile(r"(\w+)\.field_([0-9a-fA-F]+)")
_FIELD_DECL = re.compile(r"u?int(8|16|32|64)_t\s+field_([0-9a-fA-F]+)\s*;")


def _zword_binary() -> str | None:
    configured = os.environ.get("ALETHEORE_ZWORD")
    if configured and os.path.isfile(configured) and os.access(configured, os.X_OK):
        return configured
    return shutil.which("zword")


def decompile(path: Path) -> list[tuple[str, str, str]]:
    """(address, status, pseudocode) per function, or [] when Zword is unavailable or fails."""
    binary = _zword_binary()
    if binary is None:
        return []
    try:
        with tempfile.TemporaryDirectory(prefix="aletheore-zword-") as scratch:
            store = Path(scratch) / "store"
            store.mkdir(mode=0o700)
            out = Path(scratch) / "out.tsv"
            env = {"PATH": os.environ.get("PATH", ""), "HOME": scratch, "TMPDIR": scratch}
            subprocess.run(  # nosec B603 - fixed argv, no shell
                [binary, "sweep-export", str(path), "--store", str(store), "--output", str(out), "--workers", "2",
                 "--candidate-deadline-ms", "20000", "--max-scan-bytes", "134217728"],
                capture_output=True, timeout=_TIMEOUT_SECONDS, env=env, check=False,
            )
            if not out.is_file() or out.stat().st_size > _MAX_PSEUDOCODE_BYTES * 2:
                return []
            rows = []
            total = 0
            for line in out.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.split("\t")
                if len(parts) < 3:
                    continue
                try:
                    code = base64.b64decode(parts[2], validate=False).decode("utf-8", "replace")
                except ValueError:
                    continue
                total += len(code)
                if total > _MAX_PSEUDOCODE_BYTES:
                    break
                rows.append((parts[0], parts[1], code))
            return rows
    except (subprocess.TimeoutExpired, OSError):
        return []


def _to_int(text: str) -> int:
    return int(text, 16) if text.lower().startswith("0x") else int(text)


def find_decode_loops(pseudocode: str) -> list[dict]:
    """Single-byte decode loops: {address, op, key, count|None}."""
    loops = []
    for match in _DECODE_STORE.finditer(pseudocode):
        source = _SRC_BASE.search(match.group("src"))
        if not source:
            continue
        address = _to_int(source.group(1) or source.group(2))
        window = pseudocode[match.end(): match.end() + 300]
        bound = _BOUND.search(window)
        loops.append({"address": address, "op": match.group("op"), "key": _to_int(match.group("key")) & 0xFF,
                      "count": (_to_int(bound.group(1)) + 1) if bound else None})
    for match in _DECODE_STORE_KEYED.finditer(pseudocode):
        if _DECODE_STORE.match(pseudocode, match.start()):
            continue
        for operand in re.split(r"\s\^\s", match.group("expr")):
            source = _SRC_BASE.search(operand)
            if source:
                address = _to_int(source.group(1) or source.group(2))
                if address >= 0x1000:  # a data address, not a small constant offset
                    loops.append({"address": address, "op": "^*", "key": None, "count": None})
                    break
    return loops


_CRIBS = (b"curl -s https://", b"curl -fsSL http", b"wget -q -O- http", b"bash -i >& /dev/tcp/", b"/bin/sh -c ", b"powershell -enc",
          b"curl ", b"wget ", b"https://", b"http://", b"/bin/bash", b"/bin/sh", b"/dev/tcp/", b"base64 -d")


# A crib that is a payload signature by itself would make any decode "match"; the signature has to come from recovered text.
_CRIBS = tuple(crib for crib in _CRIBS if not payload_signatures(crib.decode("latin-1")))


def crib_decode(raw: bytes) -> bytes | None:
    """Recover a repeating-key XOR (period 1 to 16) from `raw` using known plaintext fragments.

    For each crib and offset the key bytes that would turn the ciphertext into the crib are derived; a key is kept only
    when those bytes are consistent with some period, and only a decode that is mostly printable text is returned.
    """
    if any(crib in raw for crib in _CRIBS):
        return None  # the plaintext is stored openly: nothing is hidden, and `strings` already shows it
    for crib in _CRIBS:
        for offset in range(0, len(raw) - len(crib) + 1):
            derived = bytes(raw[offset + i] ^ crib[i] for i in range(len(crib)))
            if not any(derived):
                continue  # already plaintext
            for period in range(1, min(16, len(crib)) + 1):
                if any(derived[i] != derived[i % period] for i in range(len(crib))):
                    continue
                key = bytearray(period)
                for i in range(len(crib)):
                    key[(offset + i) % period] = derived[i]
                if not any(key):
                    continue
                if period > len(crib):
                    continue
                decoded = bytes(b ^ key[i % period] for i, b in enumerate(raw))
                head = decoded.split(b"\x00", 1)[0]
                if len(head) >= len(crib) + 8 and sum(32 <= b < 127 or b in (9, 10) for b in head) >= 0.9 * len(head) \
                        and payload_signatures(head.decode("latin-1")):
                    return head
    return None


def find_stack_strings(pseudocode: str) -> list[str]:
    """Runs of constant stores to adjacent stack offsets, reassembled in memory order."""
    chunks: dict[tuple[str, str], dict[int, bytes]] = {}
    for match in _CONST_STORE.finditer(pseudocode):
        size = int(match.group("bits")) // 8
        value = _to_int(match.group("value")) & ((1 << (size * 8)) - 1)
        offset = _to_int(match.group("off")) * (1 if match.group("sign") == "+" else -1)
        chunks.setdefault((match.group("base"), ""), {})[offset] = value.to_bytes(size, "little")
    strings = []
    for table in chunks.values():
        run = b""
        previous_end = None
        for offset in sorted(table):
            piece = table[offset]
            if previous_end is not None and offset != previous_end:
                strings.append(run)
                run = b""
            run += piece
            previous_end = offset + len(piece)
        strings.append(run)
    widths = {name: int(bits) // 8 for bits, name in _FIELD_DECL.findall(pseudocode)}
    structs: dict[str, dict[int, bytes]] = {}
    for match in _FIELD_CHAIN.finditer(pseudocode):
        value = _to_int(match.group(2))
        for variable, field in _FIELD_REF.findall(match.group(1)):
            size = widths.get(field, 1)
            structs.setdefault(variable, {})[int(field, 16)] = (value & ((1 << (size * 8)) - 1)).to_bytes(size, "little")
    for table in structs.values():
        run, previous_end = b"", None
        for offset in sorted(table):
            if previous_end is not None and offset != previous_end:
                strings.append(run)
                run = b""
            run += table[offset]
            previous_end = offset + len(table[offset])
        strings.append(run)
    decoded = []
    for raw in strings:
        for text in re.findall(rb"[\x20-\x7e]{6,}", raw):
            decoded.append(text.decode("ascii"))
    return decoded


def _read_va(path: Path, requests: list[tuple[int, int]]) -> list[bytes | None]:
    code = "import sys; sys.path[:0]=[sys.argv.pop(1)]; from aletheore.static_analysis.binary_probe import main_read_va; main_read_va()"
    root = str(Path(__file__).resolve().parents[2])
    try:
        completed = subprocess.run(  # nosec B603 - fixed argv, our own interpreter
            [sys.executable, "-I", "-c", code, root, str(path), json.dumps(requests)],
            capture_output=True, timeout=30, env={"PATH": os.environ.get("PATH", "")}, check=False,
        )
        if completed.returncode != 0:
            return [None] * len(requests)
        return [bytes.fromhex(item) if item else None for item in json.loads(completed.stdout.decode())]
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return [None] * len(requests)


def _decode(raw: bytes, op: str, key: int, count: int | None) -> bytes:
    out = bytearray()
    for byte in raw[: count or len(raw)]:
        value = (byte ^ key) if op == "^" else (byte + key) & 0xFF if op == "+" else (byte - key) & 0xFF
        if count is None and value == 0:
            break
        out.append(value)
    return bytes(out)


def recover_hidden_strings(path: Path, pseudocode_rows: list[tuple[str, str, str]]) -> list[dict]:
    recovered: list[dict] = []
    requests: list[tuple[int, int]] = []
    loops: list[dict] = []
    for _, _, code in pseudocode_rows:
        for loop in find_decode_loops(code)[:8]:
            loops.append(loop)
            requests.append((loop["address"], min(loop["count"] or 4096, 4096)))
        for text in find_stack_strings(code)[:50]:
            recovered.append({"how": "stack-string", "text": text})
        if len(loops) >= 32:
            break
    for loop, raw in zip(loops, _read_va(path, requests) if requests else []):
        if raw and loop["op"] == "^*":
            text = crib_decode(raw)
            if text:
                recovered.append({"how": "repeating-key XOR loop (key recovered from known plaintext)", "text": text.decode("latin-1")})
        elif raw:
            text = _decode(raw, loop["op"], loop["key"], loop["count"])
            if len(text) >= 4 and sum(32 <= b < 127 for b in text) >= 0.8 * len(text):
                recovered.append({"how": f"{loop['op']}-decode loop (key 0x{loop['key']:02x})", "text": text.decode("latin-1")})
    return recovered


def deepen(path: Path, relative: str, facts: list[dict], findings: list[dict]) -> list[dict]:
    from aletheore.static_analysis.binary_artifact_scanner import _finding

    if not any(fact.get("kind") in _NATIVE_KINDS and set(fact.get("capabilities") or {}) & _TRIGGER_CAPS for fact in facts):
        return findings
    if len(facts) != 1:  # only a standalone native file can be decompiled directly
        return findings
    rows = decompile(path)
    if not rows:
        return findings
    extra = []
    for item in recover_hidden_strings(path, rows):
        signatures = payload_signatures(item["text"])
        if not signatures:
            continue
        strong = [s for s in signatures if s in _STRONG]
        extra.append(_finding(
            relative, "obfuscated-payload",
            f"A string hidden from `strings` ({item['how']}) decodes to a payload: {item['text'][:100]}",
            "HIGH" if strong else "MEDIUM", signatures=signatures, extra={"recovered_by": "decompiler"},
        ))
    return findings + extra[:5]
