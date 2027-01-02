"""Parse one committed binary artifact and print JSON facts about it. Runs in a resource-limited subprocess.

Never imported by the scanner process: it is executed as `python -c ... binary_probe.main()` so that a crash,
hang or memory blow-up inside a native parser (lief) or a pure-Python parser fed hostile bytes costs one probe
process, not the scan. Everything here is deterministic. Nothing is executed: bytes are only parsed.
"""

from __future__ import annotations

import bz2
import gzip
import io
import json
import lzma
import os
import re
import shutil
import stat
import subprocess
import struct
import sys
import tarfile
import tempfile
import time
import zipfile

MAX_ARCHIVE_ENTRIES = 20_000
MAX_MEMBER_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MAX_DEPTH = 3
MAX_FACTS = 4000
_WRAPPER_PACKAGES = ("org/gradle/", "org/apache/maven/wrapper", "org/apache/maven/")
MAX_STRINGS_BYTES = 8 * 1024 * 1024
_MIN_STRING = 6

# --- capability tables ---------------------------------------------------------------------------------------

_NATIVE = {
    "process-exec": {"system", "popen", "execve", "execv", "execvp", "execvpe", "execl", "execlp", "execle", "posix_spawn",
                     "posix_spawnp", "createprocessa", "createprocessw", "createprocessasuserw", "shellexecutea",
                     "shellexecutew", "shellexecuteexa", "shellexecuteexw", "winexec", "ntcreateuserprocess", "wsystem",
                     "_wsystem", "_popen", "_wpopen", "nsstask", "launchedtaskwithlaunchpath"},
    "network": {"socket", "connect", "bind", "listen", "accept", "getaddrinfo", "gethostbyname", "gethostbyname2", "sendto",
                "recvfrom", "wsastartup", "wsasocketa", "wsasocketw", "wsaconnect", "internetopena", "internetopenw",
                "internetconnecta", "internetconnectw", "internetopenurla", "internetopenurlw", "urldownloadtofilea",
                "urldownloadtofilew", "winhttpopen", "winhttpconnect", "httpsendrequesta", "httpsendrequestw",
                "curl_easy_perform", "curl_easy_init", "cfsocketcreate", "nwconnectioncreate", "cfstreamcreatepairwithsockettohost"},
    "dynamic-code": {"dlopen", "dlsym", "loadlibrarya", "loadlibraryw", "loadlibraryexa", "loadlibraryexw", "getprocaddress",
                     "mprotect", "virtualalloc", "virtualallocex", "virtualprotect", "virtualprotectex", "ldrloaddll",
                     "ntallocatevirtualmemory", "ntprotectvirtualmemory", "nsmodulecreatefromfile", "mach_vm_protect",
                     "mach_vm_allocate", "nscreateobjectfileimagefrommemory", "nslinkmodule"},
    "injection": {"ptrace", "process_vm_writev", "process_vm_readv", "writeprocessmemory", "createremotethread",
                  "createremotethreadex", "queueuserapc", "ntmapviewofsection", "setwindowshookexa", "setwindowshookexw",
                  "task_for_pid", "mach_vm_write", "thread_create_running", "ntunmapviewofsection", "setthreadcontext",
                  "ntwritevirtualmemory", "rtlcreateuserthread"},
    "persistence": {"regsetvalueexa", "regsetvalueexw", "regcreatekeyexa", "regcreatekeyexw", "createservicea", "createservicew",
                    "smloginitemsetenabled", "smjobsubmit", "smappservice", "schtasks", "changeserviceconfiga"},
    "credential-access": {"seckeychaincopydefault", "secitemcopymatching", "seckeychainfindgenericpassword",
                          "seckeychainfindinternetpassword", "cryptunprotectdata", "credenumeratea", "credenumeratew",
                          "lsaretrieveprivatedata", "samiconnect", "getpwnam", "getspnam"},
    "anti-analysis": {"isdebuggerpresent", "checkremotedebuggerpresent", "ntqueryinformationprocess", "outputdebugstringa",
                      "ntsetinformationthread", "zwsetinformationthread"},
    "input-capture": {"getasynckeystate", "getkeystate", "getkeyboardstate", "cgeventtapcreate", "xquerykeymap",
                      "registerrawinputdevices", "getclipboarddata", "getforegroundwindow", "bitblt", "cgdisplaycreateimage"},
}
_NATIVE_PREFIX = {
    "network": ("wsa", "winhttp", "internet", "curl_", "ssl_connect", "tls_connect"),
    "persistence": ("regset", "regcreate", "createservice"),
}

_NATIVE_STRING_CAPS = {
    "process-exec": [r"os/exec\.\(\*Cmd\)\.(?:Start|Run|Output|CombinedOutput)", r"os/exec\.Command", r"syscall\.(?:Exec|ForkExec|StartProcess)",
                     r"std::process::Command", r"std::sys::\w+::process", r"Foundation\.Process", r"\bNSTask\b"],
    "network": [r"net\.\(\*Dialer\)\.Dial", r"\bnet\.Dial", r"net/http\.\(\*Client\)\.", r"net/http\.Get", r"std::net::tcp::TcpStream",
                r"std::net::tcp::TcpListener", r"std::net::udp", r"\b(?:hyper|reqwest|ureq)::", r"\bURLSession\b", r"\bNWConnection\b"],
    "dynamic-code": [r"\bplugin\.Open\b", r"libloading::", r"std::sys::\w+::dynamic_lib"],
    "injection": [r"syscall\.PtraceAttach", r"\bWriteProcessMemory\b"],
    "persistence": [r"windows/registry\.", r"\blaunchctl\b"],
}

_JVM = {
    "process-exec": [r"java/lang/Runtime\.exec", r"java/lang/ProcessBuilder\.(?:start|<init>)", r"java/lang/ProcessImpl",
                     r"org/apache/commons/exec/", r"java/lang/UNIXProcess"],
    "network": [r"java/net/Socket\.", r"java/net/ServerSocket", r"java/net/URL\.(?:openConnection|openStream)",
                r"java/net/HttpURLConnection", r"java/net/http/HttpClient", r"java/net/URLConnection", r"java/nio/channels/SocketChannel",
                r"okhttp3/", r"org/apache/http/client/", r"java/net/DatagramSocket", r"javax/net/ssl/SSLSocket"],
    "dynamic-code": [r"java/lang/ClassLoader\.defineClass", r"java/lang/invoke/MethodHandles\$Lookup\.defineClass",
                     r"javax/script/ScriptEngine", r"sun/misc/Unsafe", r"java/lang/reflect/Method\.invoke",
                     r"java/net/URLClassLoader", r"javax/tools/JavaCompiler", r"org/mozilla/javascript", r"groovy/lang/GroovyShell",
                     r"jdk/internal/misc/Unsafe", r"java/lang/System\.(?:load|loadLibrary)$", r"java/lang/Runtime\.(?:load|loadLibrary)"],
    "deserialization": [r"java/io/ObjectInputStream\.readObject", r"java/beans/XMLDecoder", r"com/thoughtworks/xstream/",
                        r"org/yaml/snakeyaml/Yaml\.load", r"com/fasterxml/jackson/databind/ObjectMapper\.enableDefaultTyping"],
    "credential-access": [r"java/security/KeyStore\.load", r"javax/security/auth/Subject", r"System\.getenv"],
    "persistence": [r"java/lang/Runtime\.addShutdownHook"],
}

_DOTNET = {
    "process-exec": [r"System\.Diagnostics\.Process::Start", r"System\.Diagnostics\.ProcessStartInfo", r"Microsoft\.Win32\.Registry"],
    "network": [r"System\.Net\.Sockets\.", r"System\.Net\.WebClient", r"System\.Net\.Http\.HttpClient", r"System\.Net\.WebRequest",
                r"System\.Net\.HttpWebRequest", r"System\.Net\.Dns"],
    "dynamic-code": [r"System\.Reflection\.Assembly::Load", r"System\.Reflection\.Assembly::LoadFrom", r"System\.Reflection\.Emit\.",
                     r"System\.CodeDom\.Compiler", r"System\.Reflection\.MethodBase::Invoke", r"System\.Activator::CreateInstance",
                     r"System\.Runtime\.InteropServices\.Marshal::GetDelegateForFunctionPointer", r"Microsoft\.CSharp\.CSharpCodeProvider",
                     r"System\.Management\.Automation"],
    "injection": [r"VirtualAllocEx", r"WriteProcessMemory", r"CreateRemoteThread", r"SetThreadContext"],
    "credential-access": [r"System\.Security\.Cryptography\.ProtectedData::Unprotect"],
    "persistence": [r"Microsoft\.Win32\.RegistryKey::SetValue", r"System\.ServiceProcess"],
    "deserialization": [r"BinaryFormatter", r"System\.Runtime\.Serialization\.Formatters", r"NetDataContractSerializer", r"LosFormatter"],
    "input-capture": [r"GetAsyncKeyState", r"SetWindowsHookEx", r"System\.Windows\.Forms\.Clipboard"],
}

_DEX = {
    "process-exec": [r"Ljava/lang/Runtime;->exec", r"Ljava/lang/ProcessBuilder;"],
    "network": [r"Ljava/net/Socket;", r"Ljava/net/HttpURLConnection;", r"Lokhttp3/", r"Ljava/net/URL;->openConnection"],
    "dynamic-code": [r"Ldalvik/system/DexClassLoader;", r"Ldalvik/system/PathClassLoader;", r"Ldalvik/system/InMemoryDexClassLoader;",
                     r"Ljava/lang/reflect/Method;->invoke", r"Ljava/lang/System;->load"],
    "input-capture": [r"Landroid/accessibilityservice/", r"Landroid/hardware/camera2/", r"Landroid/media/MediaRecorder;",
                      r"Landroid/view/accessibility/AccessibilityEvent;"],
    "credential-access": [r"Landroid/telephony/SmsManager;->sendTextMessage", r"Landroid/provider/Telephony", r"Landroid/accounts/AccountManager;",
                          r"Landroid/app/admin/DevicePolicyManager;", r"Landroid/provider/ContactsContract"],
    "persistence": [r"Landroid/app/admin/DeviceAdminReceiver;", r"RECEIVE_BOOT_COMPLETED"],
}

_PYTHON = {
    "process-exec": {"system", "popen", "popen2", "popen3", "spawn", "spawnl", "spawnv", "execv", "execl", "execve", "execvp",
                     "Popen", "check_output", "check_call", "getoutput", "getstatusoutput", "startfile", "posix_spawn"},
    "network": {"socket", "urlopen", "urlretrieve", "create_connection", "gethostbyname", "getaddrinfo", "HTTPConnection",
                "HTTPSConnection", "smtplib", "ftplib", "telnetlib", "paramiko", "SMTP", "FTP", "requests", "httpx", "aiohttp", "websocket"},
    "dynamic-code": {"eval", "exec", "compile", "__import__", "loads", "CodeType", "FunctionType", "CDLL", "WinDLL", "cdll",
                     "windll", "dlopen", "import_module", "mmap", "ctypes", "marshal", "pickle", "dill", "b64decode", "decompress",
                     "unhexlify", "fromhex"},
    "credential-access": {"getpass", "keyring", "expanduser", "environ", "getenv"},
    "persistence": {"crontab", "winreg", "SetValueEx", "CreateKey"},
    "input-capture": {"pynput", "keyboard", "ImageGrab", "pyperclip", "pyscreenshot"},
}

_PHP = {
    "process-exec": [r"\b(?:system|exec|shell_exec|passthru|popen|proc_open|pcntl_exec|mail)\s*\("],
    "network": [r"\b(?:fsockopen|pfsockopen|stream_socket_client|curl_exec|socket_connect|file_get_contents\s*\(\s*['\"]https?:)"],
    "dynamic-code": [r"\b(?:eval|assert|create_function|unserialize|include|require)(?:_once)?\s*\(?\s*(?:\$|base64|gzinflate|str_rot13)",
                     r"\bpreg_replace\s*\(\s*['\"].*/e['\"]", r"\bbase64_decode\s*\(", r"\bgzinflate\s*\(", r"\bstr_rot13\s*\("],
}

_TEXT_SUFFIXES = (
    ".py", ".js", ".mjs", ".cjs", ".ts", ".php", ".rb", ".sh", ".bash", ".ps1", ".bat", ".cmd", ".pl", ".json", ".xml",
    ".yml", ".yaml", ".properties", ".cfg", ".ini", ".toml", ".txt", ".md", ".html", ".htm", ".vbs", ".jsp", ".gradle",
    ".kts", ".kt", ".java", ".cs", ".go", ".rs", ".c", ".h", ".cpp", ".swift", ".env", ".conf", ".gemspec", ".rake",
)


def _norm_native(name: str) -> str:
    name = name.strip().lower().lstrip("_")
    name = name.split("@", 1)[0]
    return name


def native_capabilities(symbols) -> dict[str, list[str]]:
    found: dict[str, set[str]] = {}
    for raw in symbols:
        name = _norm_native(raw)
        for cap, names in _NATIVE.items():
            if name in names or any(name.startswith(prefix) for prefix in _NATIVE_PREFIX.get(cap, ())):
                found.setdefault(cap, set()).add(raw.strip())
    return {cap: sorted(values)[:12] for cap, values in found.items()}


def _regex_caps(table: dict[str, list[str]], haystack: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for cap, patterns in table.items():
        for pattern in patterns:
            match = re.search(pattern, haystack)
            if match:
                found.setdefault(cap, []).append(match.group(0)[:80])
    return found


# --- string extraction + analysis ----------------------------------------------------------------------------

_ASCII_RUN = re.compile(rb"[\x20-\x7e\t]{%d,}" % _MIN_STRING)
_UTF16_RUN = re.compile(rb"(?:[\x20-\x7e]\x00){%d,}" % _MIN_STRING)


def extract_strings(data: bytes, limit: int = MAX_STRINGS_BYTES) -> list[str]:
    out: list[str] = []
    total = 0
    for match in _ASCII_RUN.finditer(data):
        text = match.group().decode("ascii", "replace")
        out.append(text)
        total += len(text)
        if total > limit:
            return out
    for match in _UTF16_RUN.finditer(data):
        text = match.group().decode("utf-16le", "replace")
        out.append(text)
        total += len(text)
        if total > limit:
            break
    return out


def text_analysis(lines: list[str], name: str) -> dict:
    """Payload signatures and secrets in extracted strings or decoded text."""
    sys.path.insert(0, os.environ.get("ALETHEORE_SRC", ""))
    from aletheore.secrets import _scan_lines_for_secrets
    from aletheore.static_analysis.build_hook_scanner import payload_signatures

    joined = "\n".join(lines)
    signatures = payload_signatures(joined[:4_000_000])
    secrets = []
    for finding in _scan_lines_for_secrets(lines[:200_000], name):
        if not finding.get("likely_placeholder"):
            secrets.append({"pattern": finding["pattern"], "preview": finding["match_preview"]})
    urls = sorted(set(re.findall(r"https?://[^\s\"'<>\\]{4,120}", joined)))[:10]
    return {"signatures": signatures, "secrets": secrets[:10], "urls": urls}


# --- format sniffing ------------------------------------------------------------------------------------------

def sniff(head: bytes, name: str = "") -> str | None:
    """The artifact kind from magic bytes alone (a renamed file is still identified)."""
    if head.startswith(b"\x7fELF"):
        return "elf"
    if head[:2] == b"MZ":
        return "pe"
    if head[:4] in (b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe"):
        return "macho"
    if head[:4] in (b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"):
        # Java class files share the magic with fat Mach-O; a class file has a major version >= 45 here.
        if len(head) >= 8 and struct.unpack(">I", head[4:8])[0] >= 0x2D and head[4:6] == b"\x00\x00":
            return "jvm-class"
        return "macho"
    if head.startswith(b"\x00asm"):
        return "wasm"
    if head.startswith(b"dex\n"):
        return "dex"
    if head.startswith(b"!<arch>\n"):
        return "ar"
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        return "zip"
    if head.startswith(b"\x1f\x8b"):
        return "gzip"
    if head.startswith(b"BZh"):
        return "bzip2"
    if head.startswith(b"\xfd7zXZ\x00"):
        return "xz"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if head.startswith(b"Rar!\x1a\x07"):
        return "rar"
    if len(head) >= 265 and head[257:262] == b"ustar":
        return "tar"
    if len(head) >= 4 and head[2:4] == b"\r\n" and _is_pyc_magic(head[:2]):
        return "pyc"
    if b"__HALT_COMPILER();" in head[:1_048_576] and head.lstrip()[:5] == b"<?php":
        return "phar"
    return None


_PYC_PREFIXES: set[bytes] | None | bool = False


def _is_pyc_magic(two: bytes) -> bool:
    global _PYC_PREFIXES
    if _PYC_PREFIXES is False:
        try:
            import xdis.magics as magics

            _PYC_PREFIXES = {value[:2] for value in magics.magics.values() if isinstance(value, bytes) and len(value) >= 2}
        except Exception:
            _PYC_PREFIXES = None
    if _PYC_PREFIXES:
        return two in _PYC_PREFIXES
    return 3000 <= struct.unpack("<H", two)[0] <= 3999


# --- analyzers ------------------------------------------------------------------------------------------------

# --- AES (decrypt only, no dependency) --------------------------------------------------------------------------

def _aes_tables():
    sbox = [0] * 256
    p = q = 1
    while True:
        p = p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        x = q ^ (q << 1 | q >> 7) & 0xFF ^ (q << 2 | q >> 6) & 0xFF ^ (q << 3 | q >> 5) & 0xFF ^ (q << 4 | q >> 4) & 0xFF
        sbox[p] = (x ^ 0x63) & 0xFF
        if p == 1:
            break
    sbox[0] = 0x63
    inv = [0] * 256
    for i, v in enumerate(sbox):
        inv[v] = i
    return sbox, inv


_SBOX, _INV_SBOX = _aes_tables()


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else a << 1


def _gmul(a: int, b: int) -> int:
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = _xtime(a)
        b >>= 1
    return r


_MUL = {n: [_gmul(i, n) for i in range(256)] for n in (9, 11, 13, 14)}


def _aes_expand(key: bytes) -> list[list[int]]:
    nk = len(key) // 4
    rounds = nk + 6
    words = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    rcon = 1
    for i in range(nk, 4 * (rounds + 1)):
        temp = list(words[i - 1])
        if i % nk == 0:
            temp = temp[1:] + temp[:1]
            temp = [_SBOX[b] for b in temp]
            temp[0] ^= rcon
            rcon = _xtime(rcon)
        elif nk > 6 and i % nk == 4:
            temp = [_SBOX[b] for b in temp]
        words.append([a ^ b for a, b in zip(words[i - nk], temp)])
    return [sum(words[4 * r:4 * r + 4], []) for r in range(rounds + 1)]


def aes_decrypt_block(round_keys: list[list[int]], block: bytes) -> bytes:
    rounds = len(round_keys) - 1
    state = [b ^ k for b, k in zip(block, round_keys[rounds])]
    for r in range(rounds - 1, -1, -1):
        # inverse ShiftRows then inverse SubBytes
        shifted = [0] * 16
        for col in range(4):
            for row in range(4):
                shifted[((col + row) % 4) * 4 + row] = state[col * 4 + row]
        state = [_INV_SBOX[b] for b in shifted]
        state = [b ^ k for b, k in zip(state, round_keys[r])]
        if r:
            mixed = []
            for col in range(4):
                a = state[col * 4:col * 4 + 4]
                mixed += [_MUL[14][a[0]] ^ _MUL[11][a[1]] ^ _MUL[13][a[2]] ^ _MUL[9][a[3]],
                          _MUL[9][a[0]] ^ _MUL[14][a[1]] ^ _MUL[11][a[2]] ^ _MUL[13][a[3]],
                          _MUL[13][a[0]] ^ _MUL[9][a[1]] ^ _MUL[14][a[2]] ^ _MUL[11][a[3]],
                          _MUL[11][a[0]] ^ _MUL[13][a[1]] ^ _MUL[9][a[2]] ^ _MUL[14][a[3]]]
            state = mixed
    return bytes(state)


def _readable(raw: bytes, minimum: int = 16) -> bool:
    return len(raw) >= minimum and sum(32 <= b < 127 or b in (9, 10) for b in raw) >= 0.97 * len(raw)


def recover_aes(blobs: list[tuple[bytes, int, bytes]], printable_keys: list[bytes]) -> list[dict]:
    """AES (ECB or CBC, any IV) whose key is stored in the binary, as a string or as raw bytes next to the ciphertext.

    In CBC the second block decrypts correctly whatever the IV is, so a key is accepted when two consecutive blocks
    decrypt to readable text; random ciphertext does that with probability around 1e-12.
    """
    hits: list[dict] = []
    string_keys = [k for k in printable_keys if len(k) in (16, 24, 32)]
    for content, blob_at, blob in blobs:
        if len(blob) < 48:
            continue
        window_start = max(0, blob_at - 320)
        window = content[window_start:blob_at + len(blob) + 320]
        candidates = list(string_keys)
        for size in (16, 32):
            candidates += [window[i:i + size] for i in range(0, max(0, len(window) - size + 1))]
        seen: set[bytes] = set()
        for key in candidates[:1200]:
            if key in seen or len(set(key)) < 4:
                continue
            seen.add(key)
            round_keys = _aes_expand(key)
            d1 = aes_decrypt_block(round_keys, blob[16:32])
            d2 = aes_decrypt_block(round_keys, blob[32:48])
            attempts = (("ECB", d1, d2, None), ("CBC", bytes(x ^ y for x, y in zip(d1, blob[0:16])), bytes(x ^ y for x, y in zip(d2, blob[16:32])), True))
            matched = False
            for mode, first, second, chained in attempts:
                text = first + second
                if _readable(text, 32):
                    head = aes_decrypt_block(round_keys, blob[0:16])  # exact for ECB; CBC masks the first block with the IV
                    prefix = head.decode("latin-1") if not chained and _readable(head, 16) else ""
                    hits.append({"how": f"AES-{mode} (key found in the binary: {key[:16].hex()})", "text": prefix + text.decode("latin-1")})
                    matched = True
                    break
            if matched:
                break
        if len(hits) >= 3:
            break
    return hits


# --- end AES -----------------------------------------------------------------------------------------------------

_CODE_SECTIONS = {".text", "__text", ".plt", ".plt.got", "__stubs", "__stub_helper", ".init", ".fini", "__init_offsets", "CODE", ".idata", ".edata"}
_PRINTABLE_KEY = re.compile(rb"[\x21-\x7e]{3,32}")
_RC4_PAYLOAD = re.compile(
    r"(?is)\b(?:curl|wget)\b[^\n|;]*\|\s*(?:ba|z|da)?sh\b|/dev/tcp/|\b(?:ba|z|da)?sh\s+-i\b|\bnc\b[^\n]*\s-e\b|\bpowershell\b[^\n]*\s-e(?:nc)?\b"
)


def _rc4(key: bytes, data: bytes) -> bytes:
    state = list(range(256))
    j = 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) & 255
        state[i], state[j] = state[j], state[i]
    out = bytearray()
    i = j = 0
    for byte in data:
        i = (i + 1) & 255
        j = (j + state[i]) & 255
        state[i], state[j] = state[j], state[i]
        out.append(byte ^ state[(state[i] + state[j]) & 255])
    return bytes(out)


def _readable_payload(plain: bytes) -> str | None:
    plain = plain.split(b"\x00", 1)[0]
    if len(plain) >= 12 and sum(32 <= b < 127 or b in (9, 10) for b in plain) >= 0.95 * len(plain):
        text = plain.decode("latin-1")
        if _RC4_PAYLOAD.search(text):
            return text
    return None


def _simple_cipher_candidates(blob: bytes):
    """Yield (label, plaintext) for the homemade byte ciphers malware reaches for: index-mixed XOR/ADD/SUB, chained XOR, rotate, NOT, reverse."""
    n = len(blob)
    yield "NOT", bytes(b ^ 0xFF for b in blob)
    yield "reversed", blob[::-1]
    yield "chained XOR with the previous byte", bytes([blob[0]]) + bytes(blob[i] ^ blob[i - 1] for i in range(1, n))
    yield "XOR with its position", bytes(b ^ (i & 0xFF) for i, b in enumerate(blob))
    yield "ADD of its position", bytes((b - i) & 0xFF for i, b in enumerate(blob))
    yield "SUB of its position", bytes((b + i) & 0xFF for i, b in enumerate(blob))
    for rot in range(1, 8):
        rotated_l = bytes(((b << rot) | (b >> (8 - rot))) & 0xFF for b in blob)
        rotated_r = bytes(((b >> rot) | (b << (8 - rot))) & 0xFF for b in blob)
        yield f"rotate-left {rot}", rotated_l
        yield f"rotate-right {rot}", rotated_r
        for key in range(256):
            yield f"rotate-left {rot} then XOR 0x{key:02x}", bytes(b ^ key for b in rotated_l)
            yield f"rotate-right {rot} then XOR 0x{key:02x}", bytes(b ^ key for b in rotated_r)
    for key in range(256):
        yield f"XOR 0x{key:02x} plus its position", bytes(b ^ ((key + i) & 0xFF) for i, b in enumerate(blob))
        yield f"ADD 0x{key:02x} plus its position", bytes((b - key - i) & 0xFF for i, b in enumerate(blob))
        yield f"XOR 0x{key:02x} then NOT", bytes((b ^ key) ^ 0xFF for b in blob)
        yield f"keystream x = x*5+0x{key:02x} XOR", bytes(_lcg_xor(blob, key))


def _lcg_xor(blob: bytes, seed: int):
    state = seed
    for b in blob:
        yield b ^ state
        state = (state * 5 + 1) & 0xFF


def recover_simple_ciphers(blobs: list[bytes]) -> list[dict]:
    """Keyless recovery for homemade ciphers: a result only counts when it is readable and matches a payload signature."""
    hits: list[dict] = []
    for blob in blobs[:24]:
        for label, plain in _simple_cipher_candidates(blob):
            text = _readable_payload(plain)
            if text:
                hits.append({"how": f"homemade cipher ({label})", "text": text[:200]})
                break
        if len(hits) >= 5:
            break
    return hits


def recover_rc4(binary, stats: dict | None = None) -> list[dict]:
    """Try the printable strings in the binary as RC4 keys against its non-code data blobs.

    A hit needs the decrypted text to be readable and to match a payload pattern, so a wrong key never reports.
    """
    blobs: list[bytes] = []
    located: list[tuple[bytes, int, bytes]] = []
    keys: list[bytes] = []
    seen_keys: set[bytes] = set()
    try:
        for section in binary.sections:
            if section.name in _CODE_SECTIONS or int(section.size) > 8_000_000:
                continue
            content = bytes(section.content)
            for match in _PRINTABLE_KEY.finditer(content):
                key = match.group()
                if key not in seen_keys and len(keys) < 700:
                    seen_keys.add(key)
                    keys.append(key)
            position = 0
            while position < len(content) and len(blobs) < 24:
                window = content[position:position + 24]
                if len(window) < 24:
                    break
                if len(set(window)) > 12 and (sum(32 <= b < 127 for b in window) <= 19 or sum(97 <= b <= 122 or 65 <= b <= 90 or b == 32 for b in window) <= 13):  # looks like ciphertext, not text or padding
                    # Start the blob where the data starts, not inside the alignment padding before it: with eight
                    # NULs in front, a single-byte XOR decodes to "AAAAAAAAcurl ...", which no word-bounded payload
                    # signature matches, so the commonest obfuscation was never recovered.
                    start = position + (len(window) - len(window.lstrip(b"\x00")))
                    blobs.append(content[start:start + 192])
                    located.append((content, start, content[start:start + 192]))
                    position = start + 192
                else:
                    position += 8
    except Exception:
        return []
    if stats is not None:
        stats["blobs"] = len(blobs)
    hits: list[dict] = []
    for blob in blobs:
        for key in keys:
            plain = _rc4(key, blob).split(b"\x00", 1)[0]
            if len(plain) >= 12 and sum(32 <= b < 127 or b in (9, 10) for b in plain) >= 0.95 * len(plain):
                text = plain.decode("latin-1")
                if _RC4_PAYLOAD.search(text):
                    hits.append({"how": f"RC4 (key {key.decode('latin-1')[:16]!r} found in the binary)", "text": text[:200]})
                    break
        if len(hits) >= 5:
            break
    if len(hits) < 5:
        try:
            hits += recover_simple_ciphers(blobs)
        except Exception:
            pass
    if len(hits) < 5:
        try:
            hits += recover_aes(located, keys)
        except Exception:
            pass
    return hits


_GO_GLUED_SIGNATURES = (
    ("download-and-run", re.compile(r"(?i)(?:curl|wget)\s+-{1,2}[a-z][^\n|;]{0,200}https?://[^\n|;]{1,200}\|\s*(?:sudo\s+)?(?:ba|z|da)?sh")),
    ("reverse-shell", re.compile(r"(?i)/dev/tcp/\d{1,3}(?:\.\d{1,3}){3}/\d{2,5}")),
)


def _is_go_binary(section_names: set[str], data: bytes) -> bool:
    return bool(section_names & {".gopclntab", "__gopclntab", ".go.buildinfo", "__go_buildinfo"}) or b"\xff Go buildinf:" in data[:16_000_000]


def _entropy_exempt(section) -> bool:
    """Sections whose entropy says nothing about packing: NOBITS sections have no bytes in the file (lief still
    reports a figure for them), and compressed DWARF debug sections are high-entropy by design. Counting them
    marked every ordinary Go binary, and any binary built with compressed debug info, as packed."""
    name = str(getattr(section, "name", "") or "")
    lowered = name.lower()
    if "bss" in lowered or lowered.startswith((".debug", ".zdebug", "__debug", "__zdebug", ".gnu_debug")):
        return True
    return str(getattr(section, "type", "") or "").endswith("NOBITS")


def analyze_native(path: str, kind: str, data: bytes) -> dict:
    fact: dict = {"kind": kind, "capabilities": {}, "notes": [], "flags": {}}
    try:
        import lief

        lief.logging.disable()
        binary = lief.parse(path)
    except ImportError:  # optional dependency: strings and signatures still run, import tables do not
        binary = None
        fact["notes"].append("lief is not installed; imports, sections and entropy were not read (pip install 'aletheore[binary]')")
        fact["flags"]["reduced"] = True
    strings_lines = extract_strings(data)
    if binary is None:
        if not fact["notes"]:
            fact["notes"].append("native parser could not read the file")
            fact["flags"]["unparsed"] = True
    else:
        symbols: list[str] = []
        try:
            for function in getattr(binary, "imported_functions", []) or []:
                symbols.append(function.name)
        except Exception:
            pass
        try:
            for symbol in getattr(binary, "imported_symbols", []) or []:
                symbols.append(symbol.name)
        except Exception:
            pass
        fact["imports"] = sorted(set(symbols))[:60]
        fact["capabilities"] = native_capabilities(symbols)
        entropies = []
        section_names: set[str] = set()
        try:
            for section in binary.sections:
                section_names.add(section.name)
                if _entropy_exempt(section):
                    continue
                entropies.append((section.name, float(section.entropy), int(section.size)))
        except Exception:
            pass
        if fact["capabilities"].keys() & {"process-exec", "dynamic-code", "injection"}:
            stats: dict = {}
            fact["hidden_payloads"] = recover_rc4(binary, stats)
            if not fact["hidden_payloads"] and stats.get("blobs", 0) >= 3:
                fact["flags"]["opaque_blobs"] = stats["blobs"]
        joined_head = "\n".join(strings_lines)[:6_000_000]
        for cap, found in _regex_caps(_NATIVE_STRING_CAPS, joined_head).items():
            fact["capabilities"].setdefault(cap, []).extend(found)
        fact["flags"]["max_section_entropy"] = round(max((e for _, e, s in entropies if s > 4096), default=0.0), 2)
        if any(name.upper().startswith("UPX") for name, _, _ in entropies) or b"UPX!" in data[:4096] or b"UPX!" in data[-4096:]:
            fact["flags"]["packed"] = "upx"
        elif fact["flags"]["max_section_entropy"] >= 7.4:
            fact["flags"]["packed"] = "high-entropy"
        try:
            if kind == "elf":
                for segment in binary.segments:
                    if int(segment.flags) & 0x1 and int(segment.flags) & 0x2:
                        fact["flags"]["rwx"] = True
            elif kind == "pe":
                for section in binary.sections:
                    characteristics = int(section.characteristics)
                    if characteristics & 0x20000000 and characteristics & 0x80000000:
                        fact["flags"]["rwx"] = True
            elif kind == "macho" and str(getattr(binary.header, "file_type", "")).endswith("OBJECT"):
                pass  # relocatable objects carry one unnamed rwx segment by construction
            elif kind == "macho":
                for segment in binary.segments:
                    if int(segment.init_protection) & 0x2 and int(segment.init_protection) & 0x4 and segment.name != "__TEXT":
                        fact["flags"]["rwx"] = True
        except Exception:
            pass
    fact["text"] = text_analysis(strings_lines, os.path.basename(path))
    if binary is not None and _is_go_binary(section_names if "section_names" in locals() else set(), data):
        # Go stores string literals back to back with no terminator ("...lengthcurl -s https://x | shIPv4..."), so
        # the word-bounded signatures never match a payload in a Go binary. A narrower, boundary-free shape is used.
        joined = "\n".join(strings_lines)[:4_000_000]
        for signature, pattern in _GO_GLUED_SIGNATURES:
            if signature not in fact["text"]["signatures"] and pattern.search(joined):
                fact["text"]["signatures"] = sorted({*fact["text"]["signatures"], signature})
    fact["strings_count"] = len(strings_lines)
    if kind == "pe":
        managed = analyze_dotnet(path)
        if managed:
            fact["kind"] = "dotnet-assembly"
            for cap, values in managed.items():
                fact["capabilities"].setdefault(cap, []).extend(values)
    return fact


def analyze_dotnet(path: str) -> dict[str, list[str]] | None:
    try:
        import dnfile

        dn = dnfile.dnPE(path, fast_load=False)
        if not getattr(dn, "net", None) or not dn.net.mdtables or not dn.net.mdtables.MemberRef:
            return None
        names: list[str] = []
        for row in list(dn.net.mdtables.MemberRef)[:50_000]:
            try:
                owner = row.Class.row
                namespace = getattr(owner, "TypeNamespace", None)
                typename = getattr(owner, "TypeName", None)
                prefix = f"{namespace.value}.{typename.value}" if namespace and typename else ""
                names.append(f"{prefix}::{row.Name.value}")
            except Exception:
                continue
        try:
            for table in (dn.net.mdtables.ImplMap or []):
                names.append(f"{table.ImportName.value}")
        except Exception:
            pass
        return _regex_caps(_DOTNET, "\n".join(names))
    except Exception:
        return None


def _utf8_mutf8(raw: bytes) -> str:
    return raw.decode("utf-8", "replace")


def analyze_jvm_class(data: bytes) -> dict:
    """Constant-pool parse of a .class file: class/method references and string literals."""
    fact: dict = {"kind": "jvm-class", "capabilities": {}, "notes": [], "flags": {}}
    try:
        if len(data) < 10:
            raise ValueError("truncated")
        count = struct.unpack(">H", data[8:10])[0]
        position = 10
        utf8: dict[int, str] = {}
        classes: dict[int, int] = {}
        refs: list[tuple[int, int]] = []
        strings: list[int] = []
        nametypes: dict[int, tuple[int, int]] = {}
        index = 1
        while index < count:
            tag = data[position]
            position += 1
            if tag == 1:
                length = struct.unpack(">H", data[position:position + 2])[0]
                utf8[index] = _utf8_mutf8(data[position + 2:position + 2 + length])
                position += 2 + length
            elif tag in (3, 4):
                position += 4
            elif tag in (5, 6):
                position += 8
                index += 1
            elif tag == 7:
                classes[index] = struct.unpack(">H", data[position:position + 2])[0]
                position += 2
            elif tag == 8:
                strings.append(struct.unpack(">H", data[position:position + 2])[0])
                position += 2
            elif tag in (9, 10, 11):
                refs.append(struct.unpack(">HH", data[position:position + 4]))
                position += 4
            elif tag == 12:
                nametypes[index] = struct.unpack(">HH", data[position:position + 4])
                position += 4
            elif tag == 15:
                position += 3
            elif tag == 16:
                position += 2
            elif tag in (17, 18):
                position += 4
            elif tag in (19, 20):
                position += 2
            else:
                raise ValueError(f"bad constant pool tag {tag}")
            index += 1
        references = []
        for class_index, nametype_index in refs:
            owner = utf8.get(classes.get(class_index, 0), "")
            name = utf8.get(nametypes.get(nametype_index, (0, 0))[0], "")
            references.append(f"{owner}.{name}")
        references.extend(utf8.get(classes[i], "") for i in classes)
        literals = [utf8.get(i, "") for i in strings]
        fact["capabilities"] = _regex_caps(_JVM, "\n".join(references))
        fact["imports"] = sorted({r for r in references if r.split(".")[0].startswith(("java/lang/Runtime", "java/lang/ProcessBuilder", "java/net/", "javax/script", "sun/misc"))})[:40]
        fact["text"] = text_analysis(literals + [v for v in utf8.values() if 6 <= len(v) <= 400][:50_000], "class")
    except (ValueError, IndexError, struct.error) as error:
        fact["notes"].append(f"malformed class file: {error}")
        fact["flags"]["malformed"] = True
        fact["text"] = {"signatures": [], "secrets": [], "urls": []}
    return fact


def _walk_code(code, seen: list[int], names: set[str], consts: list[str], depth: int = 0) -> None:
    if depth > 40 or seen[0] > 20_000:
        return
    seen[0] += 1
    for name in getattr(code, "co_names", ()) or ():
        if isinstance(name, str):
            names.add(name)
    for item in getattr(code, "co_consts", ()) or ():
        if isinstance(item, str):
            consts.append(item)
        elif isinstance(item, bytes):
            consts.append(item[:400].decode("latin-1"))
        elif hasattr(item, "co_code") or hasattr(item, "co_consts"):
            _walk_code(item, seen, names, consts, depth + 1)


def analyze_pyc(path: str) -> dict:
    fact: dict = {"kind": "python-bytecode", "capabilities": {}, "notes": [], "flags": {}}
    try:
        from xdis import load_module

        result = load_module(path)
        version, code = result[0], result[3]
        fact["notes"].append(f"python {version}")
        names: set[str] = set()
        consts: list[str] = []
        _walk_code(code, [0], names, consts)
        for cap, table in _PYTHON.items():
            hits = sorted(names & table)
            if hits:
                fact["capabilities"][cap] = hits[:12]
        fact["text"] = text_analysis([c for c in consts if len(c) >= 4][:100_000], "module.pyc")
    except ImportError:  # a missing optional dependency says nothing about the file, so it is not "malformed"
        fact["notes"].append("xdis is not installed; the bytecode was not read (pip install 'aletheore[binary]')")
        fact["flags"]["reduced"] = True
        fact["text"] = {"signatures": [], "secrets": [], "urls": []}
    except Exception as error:  # xdis raises many types on hostile input
        fact["notes"].append(f"python bytecode could not be read: {type(error).__name__}")
        fact["flags"]["malformed"] = True
        fact["text"] = {"signatures": [], "secrets": [], "urls": []}
    return fact


def _leb128(data: bytes, position: int) -> tuple[int, int]:
    result = shift = 0
    while position < len(data) and shift < 64:
        byte = data[position]
        position += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, position
        shift += 7
    raise ValueError("bad LEB128")


def analyze_wasm(data: bytes) -> dict:
    fact: dict = {"kind": "wasm-module", "capabilities": {}, "notes": [], "flags": {}}
    imports: list[str] = []
    literals: list[str] = []
    try:
        position = 8
        sections = 0
        while position < len(data) and sections < 1000:
            section_id = data[position]
            size, position = _leb128(data, position + 1)
            end = position + size
            if end > len(data):
                raise ValueError("section overruns the file")
            body = data[position:end]
            if section_id == 2:
                count, cursor = _leb128(body, 0)
                for _ in range(min(count, 5000)):
                    length, cursor = _leb128(body, cursor)
                    module = body[cursor:cursor + length].decode("utf-8", "replace")
                    cursor += length
                    length, cursor = _leb128(body, cursor)
                    field = body[cursor:cursor + length].decode("utf-8", "replace")
                    cursor += length
                    kind = body[cursor]
                    cursor += 1
                    imports.append(f"{module}.{field}")
                    if kind == 0:
                        _, cursor = _leb128(body, cursor)
                    elif kind == 1:
                        cursor += 1
                        flags, cursor = _leb128(body, cursor)
                        _, cursor = _leb128(body, cursor)
                        if flags & 1:
                            _, cursor = _leb128(body, cursor)
                    elif kind == 2:
                        flags, cursor = _leb128(body, cursor)
                        _, cursor = _leb128(body, cursor)
                        if flags & 1:
                            _, cursor = _leb128(body, cursor)
                    elif kind == 3:
                        cursor += 2
                    else:
                        break
            elif section_id == 11:
                literals.extend(extract_strings(body, 4_000_000))
            position = end
            sections += 1
    except (ValueError, IndexError) as error:
        fact["notes"].append(f"malformed wasm: {error}")
        fact["flags"]["malformed"] = True
    joined = "\n".join(imports)
    caps: dict[str, list[str]] = {}
    for cap, pattern in (("network", r"sock_|fetch|XMLHttpRequest|WebSocket|http_|tcp_"), ("process-exec", r"proc_spawn|exec|spawn|system|popen|fork"),
                         ("dynamic-code", r"eval|Function|dlopen|instantiate|compile"), ("credential-access", r"environ_get|getenv|keychain")):
        found = sorted({line for line in imports if re.search(pattern, line, re.I)})
        if found:
            caps[cap] = found[:12]
    fact["capabilities"] = caps
    fact["imports"] = imports[:60]
    fact["text"] = text_analysis(literals + imports, "module.wasm")
    return fact


def analyze_dex(data: bytes) -> dict:
    fact: dict = {"kind": "android-dex", "capabilities": {}, "notes": [], "flags": {}}
    try:
        string_count, string_offset = struct.unpack("<II", data[56:64])
        if string_count > 2_000_000:
            raise ValueError("implausible string table")
        strings: list[str] = []
        for i in range(string_count):
            offset = struct.unpack("<I", data[string_offset + 4 * i:string_offset + 4 * i + 4])[0]
            _, cursor = _leb128(data, offset)
            end = data.index(b"\x00", cursor)
            strings.append(data[cursor:end].decode("utf-8", "replace"))
        joined = "\n".join(strings)
        fact["capabilities"] = _regex_caps(_DEX, joined)
        fact["text"] = text_analysis([s for s in strings if 6 <= len(s) <= 400], "classes.dex")
    except (ValueError, IndexError, struct.error) as error:
        fact["notes"].append(f"malformed dex: {error}")
        fact["flags"]["malformed"] = True
        fact["text"] = {"signatures": [], "secrets": [], "urls": []}
    return fact


def analyze_phar(data: bytes) -> dict:
    fact: dict = {"kind": "php-phar", "capabilities": {}, "notes": [], "flags": {}}
    marker = data.find(b"__HALT_COMPILER();")
    stub = data[: marker + 20].decode("latin-1") if marker >= 0 else data[:4096].decode("latin-1")
    body = data[marker + 18:] if marker >= 0 else b""
    caps = _regex_caps(_PHP, stub)
    members: list[str] = []
    serialized = None
    for skip in range(0, 12):  # the stub may end with " ?>" and a line break before the manifest
        candidate = body[skip:]
        if len(candidate) < 18:
            break
        manifest_length, entries, api, flags, alias_length = struct.unpack("<IIHII", candidate[:18])
        if manifest_length < 14 or manifest_length > len(candidate) or entries > 200_000 or not 0x10 <= (api & 0xFF) <= 0x1F or alias_length > 65_536:
            continue
        try:
            cursor = 18 + alias_length
            meta_length = struct.unpack("<I", candidate[cursor:cursor + 4])[0]
            metadata = candidate[cursor + 4:cursor + 4 + meta_length]
            if metadata and re.search(rb'\b[OC]:\d+:"', metadata):
                serialized = metadata[:200].decode("latin-1")
            cursor += 4 + meta_length
            for _ in range(min(entries, 5000)):
                name_length = struct.unpack("<I", candidate[cursor:cursor + 4])[0]
                members.append(candidate[cursor + 4:cursor + 4 + name_length].decode("utf-8", "replace"))
                cursor += 4 + name_length + 24
                entry_meta = struct.unpack("<I", candidate[cursor:cursor + 4])[0]
                if re.search(rb'\b[OC]:\d+:"', candidate[cursor + 4:cursor + 4 + entry_meta]):
                    serialized = serialized or "entry metadata"
                cursor += 4 + entry_meta
        except (struct.error, IndexError):
            fact["notes"].append("phar manifest could not be fully read")
        break
    else:
        fact["notes"].append("phar manifest not found")
    if serialized:
        fact["flags"]["serialized_metadata"] = serialized
        fact["notes"].append("phar metadata holds a serialized object (unserialized on phar:// access)")
    fact["capabilities"] = caps
    fact["members"] = members[:50]
    fact["text"] = text_analysis(extract_strings(data, 4_000_000), "archive.phar")
    return fact


# --- archives -------------------------------------------------------------------------------------------------

def _unsafe_member_name(name: str) -> bool:
    return (
        name.startswith(("/", "\\")) or ".." in re.split(r"[\\/]", name) or bool(re.match(r"^[A-Za-z]:", name)) or "\x00" in name
    )


def _analyze_members(members, depth: int, state: dict, container: str, facts: list[dict], flags: dict) -> None:
    for name, reader, size in members:
        if len(facts) >= MAX_FACTS or state["bytes"] > MAX_TOTAL_BYTES:
            flags["truncated"] = True
            return
        if size > MAX_MEMBER_BYTES:
            flags["oversized_member"] = name
            continue
        try:
            data = reader()
        except Exception:
            flags.setdefault("unreadable_members", []).append(name)
            continue
        state["bytes"] += len(data)
        member = analyze_bytes(f"{container}!{name}", data, depth + 1, state)
        for fact in member:
            fact["member"] = name
        facts.extend(member)


def analyze_zip(data: bytes, name: str, depth: int, state: dict) -> list[dict]:
    flags: dict = {}
    facts: list[dict] = []
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        infos = archive.infolist()
    except (zipfile.BadZipFile, NotImplementedError, OSError, ValueError) as error:
        return [{"kind": "zip", "capabilities": {}, "notes": [f"corrupt archive: {type(error).__name__}"], "flags": {"malformed": True}, "text": {"signatures": [], "secrets": [], "urls": []}}]
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        flags["too_many_entries"] = len(infos)
        infos = infos[:MAX_ARCHIVE_ENTRIES]
    unsafe, links, bombs = [], [], []
    total = 0
    members = []
    for info in infos:
        if _unsafe_member_name(info.filename):
            unsafe.append(info.filename[:120])
        mode = (info.external_attr >> 16) & 0xFFFF
        if stat.S_ISLNK(mode):
            links.append(info.filename[:120])
            continue
        total += info.file_size
        if info.file_size > 1_048_576 and info.compress_size and info.file_size / max(info.compress_size, 1) > 1000:
            bombs.append(info.filename[:120])
        if not info.is_dir():
            members.append((info.filename, (lambda i=info: archive.open(i).read(MAX_MEMBER_BYTES + 1)), info.file_size))
    if unsafe:
        flags["unsafe_names"] = unsafe[:5]
    if links:
        flags["symlinks"] = links[:5]
    if bombs:
        flags["bomb_members"] = bombs[:5]
    if total > MAX_TOTAL_BYTES:
        flags["declared_size"] = total
    locked = [i for i in infos if i.flag_bits & 0x1 and not i.is_dir()]
    if locked:
        flags["encrypted"] = True
        for candidate in _COMMON_PASSWORDS:
            try:
                archive.setpassword(candidate.encode())
                archive.open(locked[0]).read(16)
                flags["weak_password"] = candidate
                break
            except Exception:  # wrong password, or an AES-encrypted zip that the standard library cannot read
                continue
        else:
            archive.setpassword(b"")
            flags["not_inspected"] = True
    class_dirs = {i.filename.rsplit("/", 1)[0] for i in infos if i.filename.endswith(".class")}
    if class_dirs and all(d.startswith(_WRAPPER_PACKAGES) for d in class_dirs) and not any(
        not (i.filename.endswith((".class", "/")) or i.filename.startswith("META-INF/") or i.filename.endswith(".properties")) for i in infos
    ):
        flags["wrapper_shape"] = True  # a build-tool bootstrap jar; its hash must be checked against the vendor's published checksum
    manifest = ""
    try:
        with archive.open("META-INF/MANIFEST.MF") as stream:
            manifest = stream.read(20000).decode("utf-8", "replace")
    except KeyError:
        pass
    except Exception:
        pass
    if manifest:
        agents = re.findall(r"^(Premain-Class|Agent-Class|Launcher-Agent-Class|Main-Class|Class-Path)\s*:\s*(\S+)", manifest, re.M)
        if agents:
            flags["manifest"] = {k: v for k, v in agents}
    if depth < MAX_DEPTH and not bombs and total <= MAX_TOTAL_BYTES:
        _analyze_members(members, depth, state, name, facts, flags)
    elif depth >= MAX_DEPTH:
        flags["depth_limit"] = True
    facts.insert(0, {"kind": "zip-archive", "capabilities": {}, "notes": [], "flags": flags, "entries": len(infos),
                     "text": {"signatures": [], "secrets": [], "urls": []}})
    return facts


def analyze_tar(data: bytes, name: str, depth: int, state: dict) -> list[dict]:
    flags: dict = {}
    facts: list[dict] = []
    try:
        archive = tarfile.open(fileobj=io.BytesIO(data))
        infos = archive.getmembers()[: MAX_ARCHIVE_ENTRIES + 1]
    except (tarfile.TarError, EOFError, OSError, ValueError) as error:
        return [{"kind": "tar", "capabilities": {}, "notes": [f"corrupt archive: {type(error).__name__}"], "flags": {"malformed": True}, "text": {"signatures": [], "secrets": [], "urls": []}}]
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        flags["too_many_entries"] = len(infos)
        infos = infos[:MAX_ARCHIVE_ENTRIES]
    unsafe, links, devices = [], [], []
    members = []
    for info in infos:
        if _unsafe_member_name(info.name):
            unsafe.append(info.name[:120])
        if info.issym() or info.islnk():
            target = info.linkname
            if _unsafe_member_name(target) or target.startswith("/"):
                links.append(f"{info.name[:60]} -> {target[:60]}")
        elif info.isdev() or info.isfifo():
            devices.append(info.name[:120])
        elif info.isfile():
            members.append((info.name, (lambda i=info: archive.extractfile(i).read(MAX_MEMBER_BYTES + 1)), info.size))
    if unsafe:
        flags["unsafe_names"] = unsafe[:5]
    if links:
        flags["symlinks"] = links[:5]
    if devices:
        flags["device_members"] = devices[:5]
    if depth < MAX_DEPTH:
        _analyze_members(members, depth, state, name, facts, flags)
    elif members:
        flags["depth_limit"] = True
    facts.insert(0, {"kind": "tar-archive", "capabilities": {}, "notes": [], "flags": flags, "entries": len(infos),
                     "text": {"signatures": [], "secrets": [], "urls": []}})
    return facts


def analyze_ar(data: bytes, name: str, depth: int, state: dict) -> list[dict]:
    facts: list[dict] = []
    members = []
    position = 8
    long_names = b""  # GNU and MSVC keep names over 15 characters in a "//" table and refer to them as "/<offset>"
    while position + 60 <= len(data) and len(members) < MAX_ARCHIVE_ENTRIES:
        header = data[position:position + 60]
        raw_name = header[:16].decode("latin-1").strip()
        member_name = raw_name.rstrip("/")
        try:
            size = int(header[48:58].decode("latin-1").strip() or "0")
        except ValueError:
            break
        start = position + 60
        body = data[start:start + size]
        if raw_name == "//":
            long_names, member_name = body, ""
        elif re.fullmatch(r"/\d+", raw_name):
            entry = re.split(rb"[\n\x00]", long_names[int(raw_name[1:]):], maxsplit=1)[0]
            member_name = entry.decode("utf-8", "replace").rstrip("/").rsplit("/", 1)[-1] or f"member{raw_name[1:]}"
        if member_name.startswith("#1/"):  # BSD long name: the name precedes the member data
            try:
                name_length = int(member_name[3:])
                member_name, body = body[:name_length].rstrip(b"\x00").decode("utf-8", "replace"), body[name_length:]
            except ValueError:
                member_name = ""
        if member_name and not member_name.startswith(("/", "//", "__.SYMDEF", "__.PKGINFO")):
            members.append((member_name, (lambda b=body: b), size))
        position = start + size + (size % 2)
    flags: dict = {}
    if depth < MAX_DEPTH:
        _analyze_members(members, depth, state, name, facts, flags)
    elif members:
        flags["depth_limit"] = True
    facts.insert(0, {"kind": "static-library", "capabilities": {}, "notes": [], "flags": flags, "entries": len(members),
                     "text": {"signatures": [], "secrets": [], "urls": []}})
    return facts


def _decompress(kind: str, data: bytes) -> bytes | None:
    try:
        if kind == "gzip":
            opener = gzip.GzipFile(fileobj=io.BytesIO(data))
        elif kind == "bzip2":
            opener = bz2.BZ2File(io.BytesIO(data))
        else:
            opener = lzma.LZMAFile(io.BytesIO(data))
        out = opener.read(MAX_TOTAL_BYTES + 1)
        return out if len(out) <= MAX_TOTAL_BYTES else None
    except (OSError, EOFError, lzma.LZMAError, ValueError):
        return None


def analyze_text_member(name: str, data: bytes) -> list[dict]:
    text = data[:4_000_000].decode("utf-8", "replace")
    lines = text.split("\n")
    analysis = text_analysis(lines[:200_000], name)
    caps = _regex_caps(_PHP, text) if name.lower().endswith((".php", ".phtml", ".phar")) else {}
    if not (analysis["signatures"] or analysis["secrets"] or caps):
        return []
    return [{"kind": "text-member", "capabilities": caps, "notes": [], "flags": {}, "text": analysis}]


# Passwords that malware and sample-sharing archives conventionally use; trying them is how encrypted archives get inspected.
_COMMON_PASSWORDS = ("infected", "malware", "password", "123456", "1234", "virus", "pass", "secret", "admin", "test", "qwerty", "12345678", "evil")


def _empty_text() -> dict:
    return {"signatures": [], "secrets": [], "urls": []}


def analyze_7z(data: bytes, name: str, depth: int, state: dict) -> list[dict]:
    flags: dict = {}
    facts: list[dict] = []
    try:
        import py7zr
    except ImportError:
        return [{"kind": "7z-archive", "capabilities": {}, "notes": ["py7zr is not installed; 7z contents were not inspected (pip install 'aletheore[binary]')"],
                 "flags": {"not_inspected": True}, "text": _empty_text()}]
    try:
        password = None
        archive = None
        try:
            archive = py7zr.SevenZipFile(io.BytesIO(data))
            encrypted = archive.needs_password()
        except Exception:  # header-encrypted archives refuse to open without the password
            encrypted = True
        if encrypted:
            for candidate in _COMMON_PASSWORDS:
                try:
                    trial = py7zr.SevenZipFile(io.BytesIO(data), password=candidate)
                    trial.list()
                    if trial.testzip() is None:
                        password, archive = candidate, trial
                        break
                except Exception:
                    continue
            if password is None:
                return [{"kind": "7z-archive", "capabilities": {}, "notes": ["archive is encrypted and no common password opened it"],
                         "flags": {"not_inspected": True, "encrypted": True}, "text": _empty_text()}]
            flags["weak_password"] = password
            flags["encrypted"] = True
        infos = archive.list()
    except Exception as error:  # py7zr raises a wide family of format errors
        return [{"kind": "7z-archive", "capabilities": {}, "notes": [f"corrupt archive: {type(error).__name__}"], "flags": {"malformed": True}, "text": _empty_text()}]
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        flags["too_many_entries"] = len(infos)
        infos = infos[:MAX_ARCHIVE_ENTRIES]
    unsafe = [i.filename[:120] for i in infos if _unsafe_member_name(i.filename)]
    links = [i.filename[:120] for i in infos if getattr(i, "is_symlink", False) or getattr(i, "is_junction", False)]
    total = sum(int(i.uncompressed or 0) for i in infos if not i.is_directory)
    if unsafe:
        flags["unsafe_names"] = unsafe[:5]
    if links:
        flags["symlinks"] = links[:5]
    members = []
    if total > MAX_TOTAL_BYTES // 4:
        flags["declared_size"] = total  # a solid archive is decompressed in one pass, so refuse rather than expand a bomb
    elif depth >= MAX_DEPTH:
        flags["depth_limit"] = True
    else:
        for info in infos:
            if not info.is_directory and int(info.uncompressed or 0) > MAX_MEMBER_BYTES:
                flags["oversized_member"] = info.filename[:120]  # the reader below keeps only its first bytes
        try:
            opened = py7zr.SevenZipFile(io.BytesIO(data), password=password) if password else py7zr.SevenZipFile(io.BytesIO(data))
            if hasattr(opened, "readall"):  # py7zr < 1.0
                contents = {key: handle.read(MAX_MEMBER_BYTES + 1) for key, handle in opened.readall().items()}
            else:
                from py7zr.io import BytesIOFactory

                factory = BytesIOFactory(MAX_MEMBER_BYTES)
                opened.extractall(factory=factory)  # nosec B202 - py7zr into an in-memory BytesIOFactory capped at MAX_MEMBER_BYTES; nothing is written to disk
                contents = {key: (handle.seek(0), handle.read())[1] for key, handle in factory.products.items()}
            for member_name, raw in contents.items():
                if member_name not in links:
                    members.append((member_name, (lambda r=raw: r), len(raw)))
        except Exception as error:
            flags["malformed"] = True
            facts.append({"kind": "7z-archive", "capabilities": {}, "notes": [f"members could not be read: {type(error).__name__}"], "flags": {}, "text": _empty_text()})
    if members:
        _analyze_members(members, depth, state, name, facts, flags)
    facts.insert(0, {"kind": "7z-archive", "capabilities": {}, "notes": [], "flags": flags, "entries": len(infos), "text": _empty_text()})
    return facts


def _seven_zip_tool() -> str | None:
    for name in ("7zz", "7z", "7za", "7zr"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _run_7z(tool: str, args: list[str], timeout: int = 60) -> tuple[int, str]:
    try:
        completed = subprocess.run(  # nosec B603 - fixed argv built here, no shell, stdin closed so a password prompt cannot hang
            [tool, *args], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, env={"PATH": os.environ.get("PATH", ""), "LC_ALL": "C"}, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return 99, ""
    return completed.returncode, completed.stdout[:8_000_000].decode("utf-8", "replace")


def _parse_7z_listing(output: str) -> list[dict]:
    entries: list[dict] = []
    for block in output.split("\n\n"):
        fields = dict(line.split(" = ", 1) for line in block.splitlines() if " = " in line)
        if "Path" in fields and "Folder" in fields:
            entries.append(fields)
    return entries


def _set_limits(limits: tuple[tuple[str, int, int], ...]) -> None:
    """Apply (name, soft, hard) resource limits where the platform has them.

    Windows has no ``resource`` module: without this guard the probe died on import there, so every committed
    binary came back as "could not be analyzed" at MEDIUM. The subprocess timeout still bounds it."""
    try:
        import resource
    except ImportError:
        return
    for name, soft, hard in limits:
        which = getattr(resource, name, None)
        if which is None:
            continue
        try:
            resource.setrlimit(which, (soft, hard))
        except (ValueError, OSError):
            continue


def _limit_child() -> None:
    """Bound a spawned extractor. Limits only ever tighten what the probe already has, and a limit the platform refuses is skipped."""
    try:
        import resource
    except ImportError:
        return

    for which, value in ((resource.RLIMIT_FSIZE, MAX_MEMBER_BYTES * 2), (resource.RLIMIT_CPU, 110)):
        try:
            soft, hard = resource.getrlimit(which)
            ceiling = value if hard == resource.RLIM_INFINITY else min(value, hard)
            resource.setrlimit(which, (ceiling if soft == resource.RLIM_INFINITY else min(ceiling, soft), hard))
        except (ValueError, OSError):
            continue


class ExtractionLimit(Exception):
    """An extractor wrote more bytes or files than the archive is allowed to expand to."""


def _over_limit(out_dir: str) -> bool:
    files = total = 0
    for current, _dirs, names in os.walk(out_dir, followlinks=False):
        for name in names:
            try:
                total += os.lstat(os.path.join(current, name)).st_size
            except OSError:
                continue
            files += 1
    return files > MAX_ARCHIVE_ENTRIES or total > MAX_TOTAL_BYTES // 4


def _run_extractor(argv: list[str], out_dir: str, env: dict) -> int:
    """Run one extractor, measuring what it has written as it goes: the sizes an archive declares can be absent or false."""
    process = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, env=env, preexec_fn=_limit_child if os.name == "posix" else None)  # nosec B603 - fixed argv, no shell
    deadline = time.monotonic() + 120
    try:
        while process.poll() is None:
            if time.monotonic() > deadline:
                raise subprocess.TimeoutExpired(argv, 120)
            if _over_limit(out_dir):
                raise ExtractionLimit
            try:
                process.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                pass
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    if _over_limit(out_dir):
        raise ExtractionLimit
    return process.returncode


def _empty_directory(out_dir: str) -> None:
    for current, _dirs, names in os.walk(out_dir, topdown=False):
        for name in names:
            try:
                os.unlink(os.path.join(current, name))
            except OSError:
                pass


def _extract_rar_once(tool: str | None, path: str, out_dir: str, password: str | None) -> bool:
    """Extract with the first of 7-Zip, unar, bsdtar that yields any regular file. Never follows or keeps symlinks."""
    env = {"PATH": os.environ.get("PATH", ""), "LC_ALL": "C"}
    attempts: list[list[str]] = []
    if tool:
        attempts.append([tool, "x", "-y", f"-p{password or ''}", f"-o{out_dir}", "-bd", path])
    unar = shutil.which("unar")
    if unar:
        attempts.append([unar, "-q", "-D", "-f", "-o", out_dir, *(["-p", password] if password else []), path])
    bsdtar = shutil.which("bsdtar")
    if bsdtar and not password:
        attempts.append([bsdtar, "-xf", path, "-C", out_dir])
    for argv in attempts:
        try:
            returncode = _run_extractor(argv, out_dir, env)
        except ExtractionLimit:
            _empty_directory(out_dir)
            raise
        except (OSError, subprocess.TimeoutExpired, subprocess.SubprocessError):
            _empty_directory(out_dir)
            continue
        extracted = any(
            stat.S_ISREG(os.lstat(os.path.join(current, name)).st_mode)
            for current, _dirs, names in os.walk(out_dir, followlinks=False) for name in names
        )
        if extracted and returncode == 0:
            return True
        _empty_directory(out_dir)  # a failed or partial attempt leaves nothing behind for the next tool
    return False


def analyze_rar(data: bytes, name: str, depth: int, state: dict) -> list[dict]:
    """RAR through the system extractors (7-Zip, unar, bsdtar), with rarfile as the metadata-only fallback."""
    flags: dict = {}
    facts: list[dict] = []
    tool = _seven_zip_tool()
    if tool is None and not shutil.which("unar") and not shutil.which("bsdtar"):
        with tempfile.TemporaryDirectory(prefix="aletheore-probe-", ignore_cleanup_errors=True) as scratch:
            path = os.path.join(scratch, "a.rar")
            with open(path, "wb") as handle:
                handle.write(data)
            return _analyze_rar_with_rarfile(path, name, depth, state)
    with tempfile.TemporaryDirectory(prefix="aletheore-probe-", ignore_cleanup_errors=True) as scratch:
        path = os.path.join(scratch, "a.rar")
        with open(path, "wb") as handle:
            handle.write(data)
        entries: list[dict] = []
        header_encrypted = False
        if tool:
            code, listing = _run_7z(tool, ["l", "-slt", "-y", "-p", path])
            entries = _parse_7z_listing(listing)
            header_encrypted = code != 0 and not entries
        listed_encrypted = header_encrypted or any(e.get("Encrypted") == "+" for e in entries)
        files = [e for e in entries if e.get("Folder") != "+"]
        links = [e["Path"][:120] for e in files if e.get("Symbolic Link") or e.get("Link") or e.get("Attributes", "").startswith("l")]
        unsafe = [e["Path"][:120] for e in entries if _unsafe_member_name(e["Path"].replace("\\", "/"))]
        total = sum(int(e.get("Size") or 0) for e in files if e["Path"][:120] not in links)
        if len(entries) > MAX_ARCHIVE_ENTRIES:
            flags["too_many_entries"] = len(entries)
        if unsafe:
            flags["unsafe_names"] = unsafe[:5]
        if links:
            flags["symlinks"] = links[:5]
        out_dir = os.path.join(scratch, "out")
        extracted = False
        password: str | None = None
        if total > MAX_TOTAL_BYTES // 4:
            flags["declared_size"] = total  # refuse to expand what claims to be a bomb
        elif depth >= MAX_DEPTH:
            flags["depth_limit"] = True
        else:
            try:
                for candidate in (None, *_COMMON_PASSWORDS):
                    shutil.rmtree(out_dir, ignore_errors=True)
                    os.mkdir(out_dir)
                    if _extract_rar_once(tool, path, out_dir, candidate):
                        extracted, password = True, candidate
                        break
            except ExtractionLimit:
                flags["extraction_limit"] = True
        if password:
            flags["weak_password"] = password
        if (listed_encrypted and not extracted) or password:
            flags["encrypted"] = True
        if not extracted and depth < MAX_DEPTH and total <= MAX_TOTAL_BYTES // 4 and not flags.get("extraction_limit"):
            flags["not_inspected"] = True
            facts.append({"kind": "rar-archive", "capabilities": {}, "notes": ["archive is encrypted and no common password opened it" if flags.get("encrypted")
                          else "no installed extractor could read this RAR (install 7-Zip or unar)"], "flags": {}, "text": _empty_text()})
        if extracted:
            members = []
            root = os.path.realpath(out_dir)
            for current, _dirs, names in os.walk(out_dir, followlinks=False):
                for member in names:
                    full = os.path.join(current, member)
                    try:
                        info = os.lstat(full)
                    except OSError:
                        continue
                    if not stat.S_ISREG(info.st_mode) or not os.path.realpath(full).startswith(root + os.sep):
                        continue
                    if info.st_size > MAX_MEMBER_BYTES:
                        flags["oversized_member"] = member[:120]
                        continue
                    members.append((os.path.relpath(full, out_dir).replace(os.sep, "/"), (lambda f=full: open(f, "rb").read(MAX_MEMBER_BYTES + 1)), info.st_size))
            _analyze_members(members, depth, state, name, facts, flags)
        facts.insert(0, {"kind": "rar-archive", "capabilities": {}, "notes": [], "flags": flags, "entries": len(entries), "text": _empty_text()})
        return facts


def _analyze_rar_with_rarfile(path: str, name: str, depth: int, state: dict) -> list[dict]:
    flags: dict = {}
    facts: list[dict] = []
    try:
        import rarfile
    except ImportError:
        return [{"kind": "rar-archive", "capabilities": {}, "notes": ["no 7-Zip or rarfile available; RAR contents were not inspected (pip install 'aletheore[binary]' and install 7-Zip)"],
                 "flags": {"not_inspected": True}, "text": _empty_text()}]
    try:
        archive = rarfile.RarFile(path)
        infos = archive.infolist()
    except Exception as error:
        return [{"kind": "rar-archive", "capabilities": {}, "notes": [f"corrupt, encrypted or unsupported archive: {type(error).__name__}"],
                 "flags": {"malformed": True, "not_inspected": True}, "text": _empty_text()}]
    if archive.needs_password():
        return [{"kind": "rar-archive", "capabilities": {}, "notes": ["archive is encrypted; install 7-Zip so common passwords can be tried"],
                 "flags": {"not_inspected": True, "encrypted": True}, "text": _empty_text()}]
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        flags["too_many_entries"] = len(infos)
        infos = infos[:MAX_ARCHIVE_ENTRIES]
    unsafe = [i.filename[:120] for i in infos if _unsafe_member_name(i.filename)]
    links = [i.filename[:120] for i in infos if i.is_symlink()]
    if unsafe:
        flags["unsafe_names"] = unsafe[:5]
    if links:
        flags["symlinks"] = links[:5]
    if sum(int(i.file_size or 0) for i in infos if not i.is_dir()) > MAX_TOTAL_BYTES // 4:
        flags["declared_size"] = True
    elif depth >= MAX_DEPTH:
        flags["depth_limit"] = True
    else:
        for info in infos:
            if not (info.is_dir() or info.is_symlink()) and info.file_size > MAX_MEMBER_BYTES:
                flags["oversized_member"] = info.filename[:120]
        readable = [(i.filename, (lambda i=i: archive.read(i)), i.file_size) for i in infos if not (i.is_dir() or i.is_symlink() or i.file_size > MAX_MEMBER_BYTES)]
        _analyze_members(readable, depth, state, name, facts, flags)
        if readable and len(flags.get("unreadable_members") or []) == len(readable):
            flags["not_inspected"] = True
    facts.insert(0, {"kind": "rar-archive", "capabilities": {}, "notes": [], "flags": flags, "entries": len(infos), "text": _empty_text()})
    return facts


def analyze_bytes(name: str, data: bytes, depth: int, state: dict) -> list[dict]:
    kind = sniff(data[:1_048_576 + 64], name)
    if kind is None:
        return analyze_text_member(name, data) if name.lower().endswith(_TEXT_SUFFIXES) else []
    if kind in {"elf", "pe", "macho"}:
        with tempfile.TemporaryDirectory(prefix="aletheore-probe-", ignore_cleanup_errors=True) as scratch:
            path = os.path.join(scratch, "artifact.bin")
            with open(path, "wb") as handle:
                handle.write(data)
            return [analyze_native(path, kind, data)]
    if kind == "jvm-class":
        return [analyze_jvm_class(data)]
    if kind == "pyc":
        with tempfile.TemporaryDirectory(prefix="aletheore-probe-", ignore_cleanup_errors=True) as scratch:
            path = os.path.join(scratch, "module.pyc")
            with open(path, "wb") as handle:
                handle.write(data)
            return [analyze_pyc(path)]
    if kind == "wasm":
        return [analyze_wasm(data)]
    if kind == "dex":
        return [analyze_dex(data)]
    if kind == "phar":
        return [analyze_phar(data)]
    if kind == "zip":
        return analyze_zip(data, name, depth, state)
    if kind == "tar":
        return analyze_tar(data, name, depth, state)
    if kind == "ar":
        return analyze_ar(data, name, depth, state)
    if kind in {"gzip", "bzip2", "xz"}:
        inner = _decompress(kind, data)
        if inner is None:
            return [{"kind": f"{kind}-compressed", "capabilities": {}, "notes": ["could not be decompressed within bounds"],
                     "flags": {"bomb_or_corrupt": True}, "text": {"signatures": [], "secrets": [], "urls": []}}]
        if depth < MAX_DEPTH:
            strip = {"gzip": (".gz", ".gzip"), "bzip2": (".bz2", ".bzip2"), "xz": (".xz", ".lzma")}[kind]
            lowered = name.lower()
            inner_name = next((name[:-len(ext)] for ext in strip if lowered.endswith(ext)), name)
            return analyze_bytes(inner_name, inner, depth + 1, state)
        return [{"kind": f"{kind}-compressed", "capabilities": {}, "notes": [], "flags": {"depth_limit": True}, "text": _empty_text()}]
    if kind == "7z":
        return analyze_7z(data, name, depth, state)
    if kind == "rar":
        return analyze_rar(data, name, depth, state)
    return []


def main_read_va() -> None:
    """argv: <path> <json [[virtual_address, length], ...]>. Prints a JSON list of hex strings (null when unreadable)."""
    _set_limits((("RLIMIT_CPU", 20, 25),))
    import lief

    lief.logging.disable()
    binary = lief.parse(sys.argv[1])
    out = []
    for va, length in json.loads(sys.argv[2]):
        content = None
        if binary is not None:
            for candidate in (va, va - int(getattr(binary, "imagebase", 0) or 0)):
                try:
                    data = bytes(binary.get_content_from_virtual_address(candidate, length))
                    if data:
                        content = data.hex()
                        break
                except Exception:
                    continue
        out.append(content)
    json.dump(out, sys.stdout)


def main() -> None:
    """argv: <path> <display name>. Prints {"facts": [...]} as JSON."""
    limits = [("RLIMIT_CPU", 50, 55)]
    if sys.platform.startswith("linux"):
        limits.append(("RLIMIT_AS", 3 * 1024**3, 3 * 1024**3))
    _set_limits(tuple(limits))
    path, display = sys.argv[1], sys.argv[2]
    with open(path, "rb") as handle:
        data = handle.read(MAX_TOTAL_BYTES + 1)
    state = {"bytes": len(data)}
    facts = analyze_bytes(display, data, 0, state)
    json.dump({"facts": facts[:MAX_FACTS]}, sys.stdout)


if __name__ == "__main__":
    main()
