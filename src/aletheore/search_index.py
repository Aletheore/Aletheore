from __future__ import annotations

import concurrent.futures
import hashlib
import ipaddress
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from tokenizers import Tokenizer

from aletheore._lazy import lazy_module
from aletheore.safe_io import read_text_or_none
from aletheore.credentials import (
    DEFAULT_CREDENTIALS_PATH,
    HOSTED_EMBEDDINGS_DISCLOSURE,
    get_api_key,
    has_api_key,
)

httpx = lazy_module("httpx")
# Importing lancedb costs about 0.85 s (plus pyarrow), so it loads on first use:
# a command or MCP server start that never searches or builds an index skips it.
lancedb = lazy_module("lancedb")
logger = logging.getLogger(__name__)

FALLBACK_CHUNK_MAX_LINES = 200
DEFAULT_EMBEDDING_BASE_URL = "http://localhost:11434/v1"
# Was nomic-embed-text until a real, measured comparison on this repo's own
# hardware (Apple M4, Metal-accelerated Ollama): the same model as the
# hosted path, served locally via its official int8 GGUF quantization,
# embedded thrift (the largest corpus benchmarked, 13,444 chunks) in 754.7s
# versus nomic's 828.6s - 9% faster, not slower, despite being the "heavier"
# model. It also carries the retrieval-quality edge already established for
# jina over nomic (+3.9pp top-1 mean, see the embedding-model-comparison
# work), and Q8_0 is a high-fidelity quantization, not the aggressive kind
# that would give that edge back. No real downside found: both are 768-dim,
# so the switch is a routine embedder-identity change the existing
# dimension/identity guard in build_index already rebuilds safely on.
#
# hf.co/ggml-org/... rather than an Ollama-library name because there is no
# first-party Ollama listing for this model (confirmed: ollama.com/library
# 404s on it) - ggml-org is llama.cpp's own HuggingFace org, and this GGUF
# is an auto-conversion (HF's "gguf-my-repo" tool) of the real, official
# jinaai/jina-embeddings-v2-base-code weights, Apache-2.0, not a random
# third party's repack. Ollama's hf.co puller only accepts a quantization
# tag or "latest" - not a pinned commit, confirmed by testing a SHA against
# it directly and getting a 400 - so ":latest" is the only value Ollama
# will accept here. Real commit as of this change, for audit if the
# tag's target ever needs to be diffed against what was actually tested:
# 05e79e9a6c8b99491e92ebb28d753268f8601e3c.
DEFAULT_EMBEDDING_MODEL = "hf.co/ggml-org/jina-embeddings-v2-base-code-Q8_0-GGUF:latest"

# Real Ollama-computed content digest of the exact blob this default was
# tested against (from `ollama pull` + `GET /api/tags`, matching the
# commit above), not a guess. Since Ollama's hf.co puller has no way to
# pin a commit (see the comment above - a real 400 confirmed that), this
# is the defense-in-depth Flash Review flagged on #516: `:latest` moving
# underneath a user is undetectable without checking what actually
# landed. _verify_ollama_model_digest compares this against the real
# digest of whatever was just pulled and warns - not fails - on a
# mismatch, since a legitimate upstream update shouldn't block indexing
# outright, only be visible if it happens.
_EXPECTED_DEFAULT_MODEL_DIGEST = "e2c7054365dd21c26616f32358065f248888b0b9d1c1106b903334f10e5fa472"
OPENAI_EMBEDDING_BASE_URL = "https://api.openai.com/v1"
OPENAI_EMBEDDING_MODEL = "text-embedding-3-small"
HOSTED_EMBEDDING_MODEL = "jina-embeddings-v2-base-code"

# Aletheore's own embedding endpoint, used when a saved API token belongs to
# an entitled installation. It serves HOSTED_EMBEDDING_MODEL. The client
# does not hardcode its dimension: the provider's returned vector length is
# what the index drift check observes. Local Ollama now defaults to the same
# model (DEFAULT_EMBEDDING_MODEL, above), served via a different backend and
# quantization - the embedder-identity guard still treats hosted and local
# as distinct providers regardless, since their outputs are not proven
# identical; switching between them rebuilds the index, correctly.
HOSTED_EMBEDDING_PATH = "/v1/embeddings"
# Mirrors MAX_CHARS_PER_TEXT in github-app/app_server/embeddings_api.py.
HOSTED_MAX_CHARS_PER_TEXT = 8_000
DEFAULT_API_BASE_URL = "https://app.aletheore.com"
INDEX_DIRNAME = "index.lancedb"
TABLE_NAME = "chunks"
# Written before any embedding call, so a repo is keyword-searchable while the
# vectors are still being built - see build_index and search_index. Dropped
# once the full table lands successfully.
FTS_TABLE_NAME = f"{TABLE_NAME}_fts"


class EmbeddingProviderUnavailableError(Exception):
    pass


class IndexNotFoundError(Exception):
    pass


class IndexDimensionMismatchError(Exception):
    pass


def _default_confirm_openai_fallback() -> bool:
    print(
        "Ollama is unavailable. Aletheore can fall back to OpenAI's "
        f"'{OPENAI_EMBEDDING_MODEL}' embeddings API instead - this sends this "
        "repository's source code chunks to OpenAI's API."
    )
    return input("Continue with OpenAI embeddings? [y/N]: ").strip().lower() == "y"


# How much of a file's pre-symbol head (docstring, imports, top-level
# constants) goes into its module chunk. Generous enough for a real module
# docstring, bounded so a file with a 2,000-line lookup table before its
# first function doesn't produce one enormous chunk that matches everything.
MODULE_CHUNK_MAX_LINES = 80

# Was 5000, sized for nomic-embed-text's hard 2048-token training context
# (scan_worker/embedding_client.py records that 6600 chars succeeded and
# 6990 failed against that real model). DEFAULT_EMBEDDING_MODEL has since
# switched to jina-embeddings-v2-base-code (see this file's own history),
# which supports 8192 tokens - 4x nomic's - but this cap was never
# re-tuned after that switch, so real function bodies (this is the
# retrieval-quality path, unlike embedding_client.py's cache-similarity
# use of the same old number, which stays conservative on purpose since
# an exact match isn't needed there) were being truncated at only ~18%
# of the real available context. Re-measured directly against jina's own
# bundled tokenizer (_hosted_tokenizer, below) on real repo code: 20,000
# chars tokenizes to ~5,100-5,200 tokens across multiple real files -
# about a 36% margin under the 8192 real limit, comparable to the
# original cap's margin under nomic's limit. The constant is restated
# rather than imported because src/ must not depend on github-app/ - the
# dependency runs the other way.
#
# Truncating rather than skipping: a genuinely large function should still be
# findable by its opening, which is where the signature and docstring are.
MAX_EMBEDDING_CHARS = 20_000

# Directories and suffixes whose contents are not this repository's code.
# Measured on this repo: one minified bundle (website/vendor/motion.js) was
# 98% of the entire index's embedding cost - tree-sitter finds 271 "functions"
# in it, every one spanning lines 1-1, so each chunk contained the whole
# 44,883-token file and it was embedded 271 times over. Nobody asks questions
# about a vendored bundle, and the line-based MODULE_CHUNK_MAX_LINES cap is no
# defense because the file is a single line.
_VENDOR_DIR_MARKERS = frozenset(
    {"vendor", "vendored", "third_party", "thirdparty", "external", "dist", "bundles"}
)
_MINIFIED_SUFFIXES = (".min.js", ".min.css", ".bundle.js", ".bundle.css", "-min.js")


def _is_vendored_path(module_path: str) -> bool:
    parts = module_path.split("/")
    if any(part in _VENDOR_DIR_MARKERS for part in parts[:-1]):
        return True
    return parts[-1].endswith(_MINIFIED_SUFFIXES)


FILE_CONTEXT_MAX_CHARS = 300

_COMMENT_PREFIXES = ("#", "//", "///", "/*", "*", '"""', "'''", "--", ";;")

_LEGAL_NOISE = re.compile(
    r"copyright|all rights reserved|licen[sc]e|spdx|BSD|MIT |Apache|redistribution"
    # A bare Javadoc/PHPDoc tag line - @license is already caught above via
    # "licen[sc]e", but @author/@package/@link/@copyright/@api carry no
    # legal keyword of their own and slipped through untouched. slimphp/Slim
    # closes its banner with "@api */" on one line, which this catches at
    # the tag; the trailing "*/" is stripped separately below regardless.
    r"|^@(author|package|link|copyright|api)\b"
    # A line that is only a bare URL - the boilerplate part of a banner like
    # "Slim Framework (https://slimframework.com)" once the parenthetical
    # is split out, and common on its own as a licence-file pointer.
    r"|^https?://\S+$",
    re.IGNORECASE,
)
# The other half of that same banner shape: a project name followed by a
# parenthesised URL, with no legal keyword in it at all - "Slim Framework
# (https://slimframework.com)" reads as ordinary prose to _LEGAL_NOISE
# above, and was the single most common leaked string measured on
# slimphp/Slim (121 of 455 chunks). The cross-file repeat-count guard in
# build_chunks is the durable backstop for banners this regex doesn't
# anticipate; this catches the common shape without waiting for a second
# file to prove it's boilerplate.
_PROJECT_BANNER = re.compile(r"\([^)]*https?://[^)]*\)\s*$")

# The first of these means later comments describe that symbol, not the file.
_DEFINITION_START = re.compile(
    r"^(pub\s+)?(async\s+)?(export\s+)?(default\s+)?"
    r"(def|class|fn|func|impl|struct|enum|trait|interface|type|var|let|const|"
    r"function|module|abstract|final|public|private|protected|static|template)\b"
)


def _file_header_comment(lines: list[str]) -> str:
    """The file's leading comment/docstring text, flattened to one line.

    Stops at the first run of real code, so a mid-file comment never leaks in
    and a file whose header is only imports contributes nothing.
    """
    collected: list[str] = []
    # Set while inside a multi-line triple-quoted docstring, to the
    # delimiter that opened it. A standard Python module docstring's body
    # lines carry no per-line comment marker of their own - without this,
    # every body line falls through to "not a comment, not a definition"
    # and the whole docstring is silently dropped.
    open_triple_quote: str | None = None
    for raw in lines[:MODULE_CHUNK_MAX_LINES]:
        line = raw.strip()
        if open_triple_quote is not None:
            if not line:
                continue
            close_at = line.find(open_triple_quote)
            text = line[:close_at] if close_at != -1 else line
            text = text.strip()
            if text and not _LEGAL_NOISE.search(text) and not _PROJECT_BANNER.search(text):
                collected.append(text)
            if close_at != -1:
                open_triple_quote = None
            if sum(len(c) for c in collected) >= FILE_CONTEXT_MAX_CHARS:
                break
            continue
        if not line:
            continue
        if line.startswith(('"""', "'''")):
            delim = line[:3]
            rest = line[3:]
            close_at = rest.find(delim)
            if close_at == -1:
                # Opens here with no closing delimiter on this line - the
                # common multi-line module-docstring shape. Collect this
                # line's own trailing text, if any, then keep consuming
                # body lines until the matching close.
                text = rest.strip()
                if text and not _LEGAL_NOISE.search(text):
                    collected.append(text)
                open_triple_quote = delim
            else:
                # Single-line docstring - strip the delimiter from both
                # ends, not just the left, or the closing """ leaks into
                # the indexed text.
                text = rest[:close_at].strip()
                if text and not _LEGAL_NOISE.search(text):
                    collected.append(text)
            if sum(len(c) for c in collected) >= FILE_CONTEXT_MAX_CHARS:
                break
            continue
        if line.startswith(_COMMENT_PREFIXES):
            text = line.lstrip("/#*-!;\"' ").strip()
            # A C-style block comment's closing "*/" only ever shows up on
            # the RIGHT of whatever else is on its line (the lstrip above
            # only ever touches the left), and often rides along with
            # otherwise-harmless trailing content - slimphp/Slim closes its
            # banner with "@api */" on one line. Stripped unconditionally,
            # not just when the line is noise, since a real trailing "*/"
            # on a legitimate doc line is exactly as unwanted.
            text = re.sub(r"\*+/\s*$", "", text).strip()
            # Licence headers are the same on every file in a repo, so they
            # carry no signal and actively dilute the symbol they ride on -
            # gin's files all begin "Copyright 2013 Julien Schmidt".
            if text and not _LEGAL_NOISE.search(text) and not _PROJECT_BANNER.search(text):
                collected.append(text)
            if sum(len(c) for c in collected) >= FILE_CONTEXT_MAX_CHARS:
                break
            continue
        if _DEFINITION_START.match(line):
            # A definition means any comment from here on documents that symbol,
            # not the file. Skipping past it grabs the first class or function
            # docstring and staples that one symbol's description onto every
            # other symbol in the file - measured at Flask top-1 71.9% -> 65.6%.
            break
        # Anything else before the first definition - imports, the continuation
        # lines of a braced import block, attributes - is skipped rather than
        # treated as the end of the header. serde's `/// An efficient way of
        # discarding data...` sits after a multi-line `use crate::de::{...}`
        # block, and stopping at that block's continuation lines lost exactly
        # the sentence worth carrying.
        continue
    return " ".join(collected)[:FILE_CONTEXT_MAX_CHARS]


def _primary_symbol_docstring(module_path: str, classes: list[dict]) -> str:
    """Fallback [file] context for a file with no leading comment of its
    own: the docstring of the class/interface the file is named after -
    its identity under PHP/Java/C#/TypeScript's one-type-per-file
    convention.

    Exists because a header-less file loses ties it should win.
    slimphp/Slim's CallableResolver.php goes straight from
    declare(strict_types=1) to namespace to use - no header at all - while
    the four sibling __invoke methods that lexically collide with a
    question about "something invokable" all sit in files with a header
    docblock. _file_header_comment correctly returns "" for
    CallableResolver.php; leaving it there means the file with no context
    loses to files that have some, even when it's the right answer.

    Matched by name against the file's own stem, not "the first symbol in
    the file" - restricted this way so it can never re-introduce the bug
    _DEFINITION_START exists to prevent (stapling one symbol's docstring
    onto every other symbol in the file). A file with several classes and
    none matching its own name gets no fallback, same as today.
    """
    stem = Path(module_path).stem
    for cls in classes:
        if cls.get("name") == stem:
            return cls.get("docstring") or ""
    return ""


def _truncate_for_embedding(text: str) -> str:
    if len(text) <= MAX_EMBEDDING_CHARS:
        return text
    # Marked rather than silently cut, so a reader of the returned chunk can
    # tell the difference between a short symbol and a clipped one.
    return text[:MAX_EMBEDDING_CHARS] + "\n... (truncated for embedding)"


# PascalCase co-located test-suffix convention (FooTest.kt,
# StatisticsScreenTest.kt, BarTest.php, BarTests.swift) - the JVM shape is
# the same real, confirmed one dead_code.py's own TEST_PATH_PATTERNS
# already excludes (see its comment citing android/architecture-samples),
# never carried over to this module's own, independently-implemented
# test-path check. A bare
# _has_dotnet_test_suffix check on the filename segment can't catch this:
# it requires the "Tests?" match at the literal end of the segment, but a
# real filename ends in ".kt"/".kts"/".java", not "Test"/"Tests" - so a
# co-located test file (FooTest.kt sitting beside Foo.kt, the common
# layout for a small-to-medium JVM package with no dedicated test source
# set) was never excluded, polluting search results with test code the
# same way AutoMapper's .NET test projects did before the check above.
#
# Originally scoped to kt/kts/java only (hence the old name), but PHP
# (PHPUnit) and Swift (XCTest) use the identical "ClassNameTest(s).<ext>"
# convention - confirmed empirically missed (BarTest.php, BarTests.swift)
# while extending this same check to file-page ranking. Not JVM-specific
# at all; renamed to say what it actually matches.
_COLOCATED_TEST_SUFFIX_RE = re.compile(r"(^|/)[^/]+Tests?\.(kt|kts|java|php|swift|scala)$")

_DOTNET_TEST_SUFFIX_RE = re.compile(r"Tests?$")


def _has_dotnet_test_suffix(raw_part: str) -> bool:
    """Whether a path segment ends in a .NET-style test-project name -
    "Tests"/"Test" as its own trailing word, not a bare suffix.

    Must run on the segment's original case, before it's lowered: the
    signal that separates a real .NET test-project name from an ordinary
    English word ending in the same five letters ("Contests", "Protests",
    "Attests") is either a preceding "."/"-"/"_" separator
    (AutoMapper.DI.Tests) or a lower-to-upper case transition
    (UnitTests) - both destroyed by lowercasing first.
    """
    match = _DOTNET_TEST_SUFFIX_RE.search(raw_part)
    if match is None:
        return False
    prefix = raw_part[: match.start()]
    if not prefix:
        return True
    return prefix[-1] in "._-" or prefix[-1].islower()


def _is_test_path(module_path: str) -> bool:
    """Whether a path is test code rather than the implementation.

    Measured on this repo: tests were 485 of 793 indexed chunks (61%) and
    took 64% of all top-5 result slots, because a test shares its subject's
    identifiers and domain vocabulary while outnumbering it. Retrieval
    accuracy for "how does X work" went from 45% to 68% top-5 with these
    excluded. Someone asking how something works wants the implementation;
    if they want the test, they ask for the test by name and grep finds it.
    """
    raw_parts = module_path.split("/")
    parts = [part.lower() for part in raw_parts]
    if any(part in {"tests", "test", "spec", "__tests__", "testing"} for part in parts):
        return True
    # .NET names test projects after the assembly they cover - "UnitTests",
    # "IntegrationTests", "AutoMapper.DI.Tests" - none of which is an exact
    # match for the segments above, and none of which was being excluded.
    # Measured on AutoMapper/AutoMapper: every one of 15 questions returned
    # src/UnitTests/ files ahead of the implementation, for 0.0% top-1.
    #
    # Checked against the ORIGINAL-case segment (raw_parts), not the
    # lowered `parts` above: a bare endswith("tests") on already-lowercased
    # text can't tell "UnitTests" apart from an ordinary word that merely
    # ends in the same five letters - "Contests", "Protests", "Attests" -
    # a real false-positive class, and this is a hard exclusion (file
    # dropped from the index entirely), not a rank penalty. Matched on the
    # "Tests"/"Test" plural or singular as its own trailing word, signalled
    # by a preceding "."/"-"/"_" separator or a lower-to-upper case
    # transition (AutoMapper.DI.Tests, UnitTests) - not a bare suffix.
    if any(_has_dotnet_test_suffix(part) for part in raw_parts):
        return True
    if _COLOCATED_TEST_SUFFIX_RE.search(module_path):
        return True
    if any(part.endswith(".test") for part in parts):
        return True
    name = parts[-1]
    stem = name.rsplit(".", 1)[0]
    return (
        stem == "conftest"
        or stem.startswith("test_")
        or stem.endswith("_test")
        or stem.endswith(".test")
        or stem.endswith(".spec")
    )


# Directories a PHP, Java, or C# codebase commonly puts every interface under
# regardless of what the file itself contains - a path-level signal that
# needs no content inspection at all.
_INTERFACE_DIR_MARKERS = frozenset({"interfaces", "contracts"})

_PHP_INTERFACE_DECL = re.compile(r"^\s*interface\s+\w", re.MULTILINE)
_JAVA_CSHARP_INTERFACE_DECL = re.compile(r"^\s*(?:public\s+|internal\s+)?interface\s+\w", re.MULTILINE)
_RUST_TRAIT_DECL = re.compile(r"^\s*(?:pub\s+)?trait\s+\w", re.MULTILINE)
# A trait method WITH a default body reads `fn name(...) { ... }`; a bare
# signature ends in `;`. One match anywhere in the file is enough to treat
# the trait as having real behaviour, not just a contract.
_RUST_METHOD_WITH_BODY = re.compile(r"\bfn\s+\w[^;{}]*\{")
# Same idea for a C/C++ header: a function DEFINITION closes its parameter
# list with `{`, a prototype with `;`.
_C_FUNCTION_DEFINITION = re.compile(r"\)\s*(?:const\s*)?\{")
# TypeScript: `interface Foo` or `type Foo = ...` - either is pure API
# surface. Matched separately from any real implementation below, because
# unlike PHP/Java/C# a .ts file routinely mixes both (a types-and-helpers
# module), and only the ones with neither should be treated as pure
# contract - colinhacks/zod's enumUtil.ts is the case this exists for:
# entirely `type X = ...` inside a namespace, no function or class at all.
_TS_TYPE_DECL = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:interface|type)\s+\w", re.MULTILINE)
_TS_CLASS_OR_FUNCTION_DECL = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?(?:async\s+)?(?:class|function)\s+\w",
    re.MULTILINE,
)
# `const f = () => {}` / `const f = function() {}` - see graph.py's own
# _extract_javascript, which extracts exactly this shape as a function.
_TS_ASSIGNED_FUNCTION = re.compile(
    r"=\s*(?:async\s+)?(?:\([^()]*\)|\w+)\s*(?::[^=]+)?=>|=\s*(?:async\s+)?function\b"
)

# "abstract" is deliberately not in the modifier alternation: this decides whether a Java/C# file has a *concrete* type alongside its
# interface, and an abstract class has no instantiable implementation of its own - a file with only an interface plus an abstract class
# is still pure contract. An enum is data, not behaviour, so it does not count either.
_JAVA_CSHARP_CONCRETE_TYPE_DECL = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|sealed|static|final|partial|nested)\s+)*"
    r"(?:class|struct|record)\s+\w",
    re.MULTILINE,
)
_JAVA_CSHARP_METHOD_BODY = re.compile(r"\)\s*(?:throws\s+[^\{]+)?\{")
_JAVA_CSHARP_ABSTRACT_CLASS_DECL = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|sealed|static|final|partial)\s+)*abstract\s+"
    r"(?:(?:public|private|protected|internal|sealed|static|final|partial)\s+)*class\s+\w",
    re.MULTILINE,
)
_JAVA_CSHARP_COMMENTS = re.compile(r"/\*.*?(?:\*/|\Z)|//[^\n]*", re.DOTALL)


def _has_concrete_implementation(language: str, source: str) -> bool:
    """Return whether a declaration-looking file also contains implementation.

    Java and C# commonly colocate public interfaces with their concrete classes.
    A declaration-only penalty must apply to the former, not to the whole file.
    Interface default methods are implementation too, so a method body counts
    even when no concrete type declaration is present.
    """
    if language in ("java", "csharp"):
        source = _JAVA_CSHARP_COMMENTS.sub("\n", source)
        # An interface paired only with an abstract class is still a contract,
        # even though the abstract class may hold a method body. A method body
        # counts as implementation otherwise (an interface default method).
        return bool(
            _JAVA_CSHARP_CONCRETE_TYPE_DECL.search(source)
            or (
                _JAVA_CSHARP_METHOD_BODY.search(source)
                and not _JAVA_CSHARP_ABSTRACT_CLASS_DECL.search(source)
            )
        )
    return False


def _is_declaration_only_file(module_path: str, language: str, source: str) -> bool:
    """Whether a file is pure API surface with no implementation behind it.

    Measured on slimphp/Slim: interfaces were 17 of 72 PHP files (24%) and
    took 18 of 75 top-5 slots (24%), displacing the correct answer on 4 of 6
    misses. A declaration-only file is pure contract - rich doc-comments
    describing behaviour, nothing implementing it to dilute them - which
    makes it unusually attractive to an embedder for "how does X work" when
    the reader wants the implementation, not the interface. Same reasoning
    as _is_test_path (a test shares its subject's vocabulary while
    outnumbering it), but this is a demotion, not an exclusion: unlike a
    test, an interface is legitimately the answer to "where is the contract
    for X defined?" - see the rank penalty in _rrf_fuse.

    Java and C# files that hold an interface next to a concrete class, or an
    interface with `default` method bodies, are not declaration-only (see
    _has_concrete_implementation).

    Known gaps, left for a real corpus to surface before chasing them: Go
    interfaces (usually not split into their own file by convention, unlike
    PHP/Java/C#), and PHP abstract classes (deliberately not treated as
    declaration-only - unlike `interface`, PHP's `abstract class` routinely
    mixes abstract and fully-implemented methods in the same file).
    """
    parts = module_path.split("/")
    in_interface_dir = any(part.lower() in _INTERFACE_DIR_MARKERS for part in parts[:-1])
    name = parts[-1]
    if name.endswith(".d.ts"):
        return True
    if in_interface_dir and language not in ("php", "java", "csharp"):
        # The directory is the signal for every language except the three below, which refine it with what the file contains.
        return True
    if language == "php":
        return in_interface_dir or bool(_PHP_INTERFACE_DECL.search(source))
    if language in ("java", "csharp"):
        code = _JAVA_CSHARP_COMMENTS.sub("\n", source)
        return (in_interface_dir or bool(_JAVA_CSHARP_INTERFACE_DECL.search(code))) and not _has_concrete_implementation(language, code)
    if language == "rust":
        return bool(_RUST_TRAIT_DECL.search(source)) and not _RUST_METHOD_WITH_BODY.search(source)
    if language == "cpp" and name.endswith((".h", ".hpp")):
        return not _C_FUNCTION_DEFINITION.search(source)
    if language == "typescript":
        return bool(_TS_TYPE_DECL.search(source)) and not (
            _TS_CLASS_OR_FUNCTION_DECL.search(source) or _TS_ASSIGNED_FUNCTION.search(source)
        )
    return False


# A barrel/re-export file (packages/*/src/index.ts, a locales/*.ts
# catalogue) imports a large slice of the repo while adding little of its
# own - both conditions matter, not just a high import count: a large,
# genuinely-implemented module can legitimately import 20+ collaborators
# across hundreds of lines (a low ratio), while a thin index.ts of nothing
# but `export * from './x'` statements hits both a high absolute count and
# a high fraction of its (short) file. Line count, not stripped
# "executable" lines - the file's `lines` list is already read for
# everything else in this loop, and a barrel file's own line count is
# almost entirely import/export statements anyway, so the simpler measure
# lands in the same place here.
#
# Thresholds are a reasoned starting point (colinhacks/zod's
# packages/*/src/index.ts files are the motivating case), not measured
# against a labelled barrel-file corpus - retune once Bench-CI or a real
# polyglot fixture makes that measurement possible.
_BARREL_MIN_IMPORTS = 15
_BARREL_MIN_FANOUT_RATIO = 0.3


def _is_barrel_file(imports: list, line_count: int) -> bool:
    """Whether a file is mostly a thin re-export surface over other files."""
    if len(imports) < _BARREL_MIN_IMPORTS:
        return False
    return len(imports) / max(line_count, 1) >= _BARREL_MIN_FANOUT_RATIO


_BOILERPLATE_MIN_REPEAT_COUNT = 2


def build_chunks(evidence: dict, repo_path: Path) -> list[dict]:
    # First pass: read every file once, computing its [file] context and
    # tallying how often each distinct context string recurs across the
    # repo. A context shared by more than _BOILERPLATE_MIN_REPEAT_COUNT
    # files is boilerplate by definition - a licence banner, a
    # generated-file notice, a copyright block the regex filters above
    # didn't anticipate - not a coincidence. Measured on slimphp/Slim: 121
    # of 455 chunks carried the identical "Slim Framework
    # (https://slimframework.com) @api */" string, stamping the same 50
    # characters of noise onto a quarter of the index instead of the
    # distinguishing sentence this feature exists to add. Deterministic and
    # language-agnostic where the regex filters are neither, and it catches
    # banners no regex anticipated - the durable fix; the regexes above are
    # the quick one.
    pending: list[tuple[dict, list[str], str]] = []
    context_counts: dict[str, int] = {}
    for module in evidence["repository"]["modules"]:
        module_path = module["path"]
        if _is_test_path(module_path) or _is_vendored_path(module_path):
            continue
        file_path = repo_path / module_path
        if not file_path.exists():
            continue
        # split("\n"), never splitlines() - same real bug class found
        # and fixed elsewhere in this codebase (query.py's
        # find_symbol_source, scan_worker/jobs.py's
        # _fetch_symbol_source): splitlines() also breaks on \v, \f,
        # \x1c-\x1e, NEL, LS, and PS, none of which git treats as a
        # line boundary (only "\n" is). Every symbol chunk built below
        # is sliced out of `lines` via symbol["start_line"]/
        # ["end_line"] - real, \n-based line numbers recorded when
        # this file was parsed - so a splitlines()-produced `lines`
        # silently fed the WRONG source text into this file's own
        # search index the moment one of those characters appeared
        # anywhere earlier in the file.
        text = read_text_or_none(
            file_path,
            encoding="utf-8",
            errors="ignore",
        )
        if text is None:
            continue
        lines = text.split("\n")
        file_context = _file_header_comment(lines)
        if not file_context:
            # A header-less file loses ties it should win: slimphp/Slim's
            # CallableResolver.php has no file-level comment at all, while
            # the sibling __invoke methods it's competing against (a
            # lexical match on a question about "something invokable") sit
            # in files that do - so the actually-correct file was the only
            # one of the two with no disambiguating context. See
            # _primary_symbol_docstring.
            file_context = _primary_symbol_docstring(
                module_path, module["symbols"]["classes"]
            )
        if file_context:
            context_counts[file_context] = context_counts.get(file_context, 0) + 1
        pending.append((module, lines, file_context))

    boilerplate_contexts = {
        context for context, count in context_counts.items()
        if count > _BOILERPLATE_MIN_REPEAT_COUNT
    }

    # How many distinct files declare each symbol name, so the [file] context
    # can be spent only where it does work - see the gate in the symbol loop.
    symbol_file_counts: dict[str, int] = {}
    for pending_module, _pending_lines, _pending_context in pending:
        declared = {
            symbol["name"]
            for symbol in (
                pending_module["symbols"]["functions"]
                + pending_module["symbols"]["classes"]
                + pending_module["symbols"].get("properties", [])
                + pending_module["symbols"].get("fields", [])
            )
        }
        for name in declared:
            symbol_file_counts[name] = symbol_file_counts.get(name, 0) + 1

    chunks: list[dict] = []
    for module, lines, file_context in pending:
        module_path = module["path"]
        if file_context in boilerplate_contexts:
            file_context = ""

        # Structural metadata straight from AIR, attached to every chunk of
        # this file. Free - the scan already computed it - and it turns
        # LanceDB into something you can pre-filter rather than only rank:
        # a polyglot repo (a Python backend beside a TypeScript frontend
        # beside Terraform) otherwise ranks a matching TS chunk against a
        # Python question with nothing to separate them but embedding
        # distance. `imports` rides along unfiltered because it costs
        # nothing and saves the agent a follow-up aletheore_imports call.
        language = module.get("language", "unknown")
        imports = module.get("imports", [])

        # Computed once per file, attached to every chunk below - see
        # _is_declaration_only_file and the rank penalty in _rrf_fuse.
        is_declaration_only = _is_declaration_only_file(module_path, language, "\n".join(lines))

        # Same pattern, for the opposite problem: a barrel/re-export file
        # (packages/*/src/index.ts, a locales/*.ts catalogue) that imports
        # or re-exports a large slice of the repo has an embedding close to
        # nearly everything, so it competes against - and sometimes beats -
        # the real implementation it merely points at. See
        # _is_barrel_file and the rank penalty in _rrf_fuse.
        is_barrel_file = _is_barrel_file(imports, len(lines))

        # Members keep their own chunk - the general regime finds files
        # through a member's source that no other chunk reaches - but they
        # are marked so _rrf_fuse can demote them behind a real declaration.
        # Order matters: declarations first, so the index split below tells
        # the two apart without a second lookup.
        declaration_symbols = module["symbols"]["functions"] + module["symbols"]["classes"]
        member_symbols = (
            module["symbols"].get("properties", [])
            + module["symbols"].get("fields", [])
        )
        code_symbols = declaration_symbols + member_symbols
        first_member_index = len(declaration_symbols)
        # Constants are indexed only for files that define nothing else.
        #
        # Measured both ways. Indexing them everywhere cost accuracy on files
        # that already had functions and classes: on Flask the declarations
        # chunk of signals.py, which contains `appcontext_pushed` and
        # `appcontext_popped`, out-matched ctx.py for "the object pushed onto
        # and popped off a stack", dropping top-1 from 75.0% to 71.9%. But
        # skipping them entirely leaves declaration-only files unreachable, and
        # that is not a Python corner case - a CommonJS or Go module that is all
        # `const` had no indexable content at all.
        #
        # Restricting to files with no other symbols keeps both: a file that
        # already has code is indexed exactly as before, and a file that would
        # otherwise be empty becomes findable.
        constants = []
        if not code_symbols:
            constants = [
                c for c in module["symbols"].get("constants", []) if c.get("is_public", True)
            ]
        symbols = code_symbols + constants
        if not symbols:
            end_line = min(len(lines), FALLBACK_CHUNK_MAX_LINES)
            snippet = "\n".join(lines[:FALLBACK_CHUNK_MAX_LINES])
            chunks.append(
                {
                    "module_path": module_path,
                    "symbol_name": None,
                    "start_line": 1,
                    "end_line": end_line,
                    "language": language,
                    "imports": imports,
                    "is_declaration_only": is_declaration_only,
                    "is_barrel_file": is_barrel_file,
                    "is_member": False,
                    "text": _truncate_for_embedding(f"{module_path} (no extracted symbols)\n{snippet}"),
                }
            )
            continue

        # One chunk describing the module itself, before the per-symbol ones.
        # Without it nothing in the index answers "what is this file for" -
        # every chunk was a single function, so "how is the dependency graph
        # built" matched private helpers like _rel and _symbol_entry and
        # missed graph.py entirely. Measured on this repo: graph.py had 55
        # chunks, the earliest starting at line 66, leaving the module
        # docstring, imports and the LANGUAGE_BY_EXTENSION table unindexed -
        # and only 5 of 793 chunks described a whole module at all.
        #
        # The head of a file is where a docstring, imports and top-level
        # constants live, so it is both the best summary available and the
        # part symbol extraction structurally cannot reach.
        #
        # `functions` and `classes` are two independently file-ordered lists
        # concatenated above (code_symbols), not merged/sorted by
        # start_line - symbols[0] is only "the first symbol in the file" when
        # a function happens to come first. Whenever a class precedes the
        # first function (confirmed on this repo's own
        # github-app/app_server/url_validation.py: UnsafeURLError at line 6,
        # _is_disallowed_ip at line 13), symbols[0] resolved to the function,
        # and the "head" chunk swallowed the class's own declaration and body
        # - content already separately indexed as its own chunk - instead of
        # stopping where symbol extraction actually starts.
        head_end = min(min(s["start_line"] for s in symbols) - 1, MODULE_CHUNK_MAX_LINES)
        if head_end > 0:
            head = "\n".join(lines[:head_end]).strip()
            if head:
                symbol_names = ", ".join(s["name"] for s in symbols[:40])
                chunks.append(
                    {
                        "module_path": module_path,
                        # None marks a module chunk, matching the symbol-less
                        # fallback above so consumers need no new concept.
                        "symbol_name": None,
                        "start_line": 1,
                        "end_line": head_end,
                        "language": language,
                        "imports": imports,
                        "is_declaration_only": is_declaration_only,
                        "is_barrel_file": is_barrel_file,
                        "is_member": False,
                        # Path and symbol list join the docstring so the chunk
                        # is reachable by what the module *contains*, not only
                        # by how its author happened to describe it.
                        "text": _truncate_for_embedding(
                            f"{module_path} (module overview)\n{head}\n\ndefines: {symbol_names}"
                        ),
                    }
                )

        for symbol_index, symbol in enumerate(code_symbols):
            is_member = symbol_index >= first_member_index
            start_line = symbol["start_line"]
            end_line = symbol["end_line"]
            source = "\n".join(lines[start_line - 1:end_line])
            header = f"{module_path}::{symbol['name']} ({language})"
            # Only a symbol whose name is declared in more than one file gets
            # the file's context. The feature exists to break ties between
            # near-identical chunks - serde declares `deserialize` in 57 files,
            # slimphp/Slim declares `__invoke` in four - and a name unique to
            # one file has no tie to break. Spent on every symbol instead, the
            # same sentence is repeated across every chunk of a file and
            # dilutes each symbol's own text: measured across four corpora,
            # attaching it unconditionally cost pallets/flask 3.1 points of
            # top-1 (68.8% -> 65.6%) and gin-gonic/gin 6.7 of top-3, while
            # gating it here keeps the whole of serde's gain, which is where
            # the context earns its keep (33.3% -> 53.3% top-1 against no
            # context at all). No corpus measured regressed on any metric.
            if file_context and symbol_file_counts.get(symbol["name"], 0) > 1:
                header = f"{header}\n[file] {file_context}"
            # A symbol that is itself an interface/annotation-type is pure
            # contract on its own terms even inside a file the file-level
            # scan doesn't flag - see is_pure_declaration on _symbol_entry.
            # OR, not replace: a genuinely declaration-only file must still
            # demote every chunk it has, this only ever adds a penalty.
            chunks.append(
                {
                    "module_path": module_path,
                    "symbol_name": symbol["name"],
                    "start_line": start_line,
                    "end_line": end_line,
                    "language": language,
                    "imports": imports,
                    "is_declaration_only": is_declaration_only or symbol.get("is_pure_declaration", False),
                    "is_barrel_file": is_barrel_file,
                    "is_member": is_member,
                    "text": _truncate_for_embedding(f"{header}\n{source}"),
                }
            )

        # Module-level bindings go into ONE chunk, not one chunk each. Measured
        # on Flask's signals.py: emitting a chunk per constant produced eleven
        # ~60-character chunks like `template_rendered = _signals.signal(...)`,
        # each too thin to carry meaning on its own, and together they diluted
        # the file's representation enough to push a genuinely better chunk off
        # the top of an unrelated query. Grouped, the declarations read as the
        # single API surface they actually are.
        if constants:
            start_line = min(c["start_line"] for c in constants)
            end_line = max(c["end_line"] for c in constants)
            declared = "\n".join(
                line for line in lines[start_line - 1:end_line] if line.strip()
            )
            names = ", ".join(c["name"] for c in constants[:40])
            chunks.append(
                {
                    "module_path": module_path,
                    "symbol_name": None,
                    "start_line": start_line,
                    "end_line": end_line,
                    "language": language,
                    "imports": imports,
                    "is_declaration_only": is_declaration_only,
                    "is_barrel_file": is_barrel_file,
                    "is_member": False,
                    "text": _truncate_for_embedding(
                        f"{module_path} (module-level declarations)\n"
                        f"declares: {names}\n{declared}"
                    ),
                }
            )

    return chunks


class HostedEmbeddingUnavailableError(Exception):
    """The hosted endpoint refused or could not be reached.

    Distinct from EmbeddingProviderUnavailableError because the caller's
    recourse is different: this one is answered by upgrading, checking a
    token, or falling back to a local provider, not by starting Ollama.
    """


def _repo_id(repo_path: Path) -> str:
    """Stable, opaque identifier for a repository, derived from its resolved
    local path.

    Lets the hosted embeddings rate limit key on (installation, repo)
    instead of only installation: `aletheore watch` running against several
    repos on one token would otherwise share a single request budget, and
    one repo's rebase-heavy burst could starve the others. Never the raw
    path - just a bucket the server can count requests against without
    learning anything about the caller's filesystem.
    """
    return hashlib.sha256(str(repo_path.resolve()).encode("utf-8")).hexdigest()[:16]


# A 429 from /v1/embeddings means one of two different things: the hourly
# per-installation quota (Retry-After in the thousands of seconds) or
# app-server's concurrency cap on jina-embed momentarily saturated
# (Retry-After a few seconds - see embeddings_api's
# HOSTED_EMBED_CONCURRENCY_RETRY_AFTER_SECONDS). embed_texts_hosted can't
# tell which from the status code alone, so it retries a bounded number of
# times with a capped sleep either way: cheap in the quota case (a few short
# waits before falling through to the existing terminal behavior), and turns
# the common case - a momentary capacity blip under concurrent load - into a
# short wait instead of silently dropping to local embeddings or losing an
# in-progress index build (_embed_in_batches' fallback is all-or-nothing).
_HOSTED_EMBED_429_RETRY_ATTEMPTS = 3
_HOSTED_EMBED_429_MAX_SLEEP_SECONDS = 10.0


def embed_texts_hosted(
    texts: list[str],
    token: str,
    api_base_url: str = DEFAULT_API_BASE_URL,
    http_client: httpx.Client | None = None,
    repo_id: str | None = None,
) -> list[list[float]]:
    """Embed via Aletheore's endpoint using a saved API token.

    The entitlement decision belongs to the server: a 402 here is the gate,
    and the CLI's job is to report what the server said rather than to
    pre-judge it locally. A client-side plan check in an open-source binary
    is a suggestion; this is the real thing, and it also means a plan that
    changes mid-session is honoured without the CLI knowing anything.
    """
    client = http_client or httpx.Client(base_url=api_base_url, timeout=120.0)
    # The endpoint rejects any text over its 8,000-char ceiling with a 413,
    # which used to fail the first batch of any repo with a long function and
    # drop the whole index to local Ollama. Clamp rather than fail: the
    # opening of a chunk (signature, docstring) is what carries its meaning.
    texts = [text[:HOSTED_MAX_CHARS_PER_TEXT] for text in texts]
    body: dict = {"texts": texts}
    if repo_id:
        body["repo_id"] = repo_id

    for attempt in range(_HOSTED_EMBED_429_RETRY_ATTEMPTS + 1):
        try:
            response = client.post(
                HOSTED_EMBEDDING_PATH,
                json=body,
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.HTTPError as exc:
            raise HostedEmbeddingUnavailableError(
                f"could not reach Aletheore's embedding service ({type(exc).__name__})"
            ) from exc

        if response.status_code == 429 and attempt < _HOSTED_EMBED_429_RETRY_ATTEMPTS:
            retry_after = min(
                float(response.headers.get("Retry-After", _HOSTED_EMBED_429_MAX_SLEEP_SECONDS)),
                _HOSTED_EMBED_429_MAX_SLEEP_SECONDS,
            )
            time.sleep(retry_after)
            continue
        break

    if response.status_code == 402:
        raise HostedEmbeddingUnavailableError(_detail_of(response))
    if response.status_code == 401:
        raise HostedEmbeddingUnavailableError(
            "this API token was rejected - run 'aletheore login' again"
        )
    if response.status_code != 200:
        raise HostedEmbeddingUnavailableError(
            f"Aletheore's embedding service returned {response.status_code}: {_detail_of(response)}"
        )
    return response.json()["vectors"]


def _detail_of(response: httpx.Response) -> str:
    try:
        return str(response.json().get("detail", "")) or response.reason_phrase
    except ValueError:
        return response.reason_phrase


# Real download time for an embedding model over an ordinary connection -
# generous rather than tight, since failing this just means falling back to
# the same "ask the user to run it themselves" messaging as before this
# existed, not a hard error on its own.
OLLAMA_PULL_TIMEOUT_SECONDS = 300


def _verify_ollama_model_digest(model: str, base_url: str) -> None:
    """Warn if the model Ollama actually resolved doesn't match the digest
    this default was tested against - see _EXPECTED_DEFAULT_MODEL_DIGEST's
    own comment for why this exists (":latest" can't be pinned).

    Only meaningful for DEFAULT_EMBEDDING_MODEL - no expected digest is
    recorded for any other model (a custom one via env override, or a
    caller's own choice), so there is nothing to compare and no HTTP call
    is made. Best-effort like the pull itself: any failure to reach
    Ollama's native API (wrong version, network hiccup, endpoint moved)
    just skips the check silently rather than blocking a pull that
    otherwise succeeded.
    """
    if model != DEFAULT_EMBEDDING_MODEL:
        return
    # base_url is the OpenAI-compatible path (".../v1"); Ollama's own
    # native API - the only one that reports a model's content digest -
    # lives at the host root instead.
    native_root = base_url.rstrip("/").removesuffix("/v1")
    try:
        response = httpx.get(f"{native_root}/api/tags", timeout=10.0)
        response.raise_for_status()
        models = response.json().get("models", [])
        digest = next((m["digest"] for m in models if m.get("name") == model), None)
    except Exception:  # noqa: BLE001
        return
    if digest and digest != _EXPECTED_DEFAULT_MODEL_DIGEST:
        print(
            f"aletheore: warning - '{model}' resolved to digest {digest[:12]}, "
            f"not the {_EXPECTED_DEFAULT_MODEL_DIGEST[:12]} this default was tested "
            "against. The upstream model may have changed; embeddings should still "
            "work, but retrieval quality is no longer verified against this exact "
            "build.",
            file=sys.stderr,
        )


def _try_auto_pull_ollama_model(model: str, base_url: str = DEFAULT_EMBEDDING_BASE_URL) -> bool:
    """Ollama is reachable but doesn't have `model` pulled yet - a normal
    first-run state, not a real failure - so pull it automatically instead
    of making the user run a separate command before trying again. Returns
    True if the pull succeeded (the caller should retry the embedding call),
    False if it didn't (no `ollama` CLI on PATH, network failure, pull
    itself failed) - the caller falls back to the same unavailable-provider
    handling as any other failure in that case."""
    ollama_path = shutil.which("ollama")
    if ollama_path is None:
        return False
    print(
        f"aletheore: local embedding model '{model}' isn't pulled yet - running "
        f"'ollama pull {model}' now (this only happens once)...",
        file=sys.stderr,
    )
    try:
        # Bandit B607: pass the path shutil.which just resolved, not a bare
        # "ollama" - a bare name re-resolves PATH again at execution time,
        # which could pick up a different binary than the one just checked.
        result = subprocess.run(
            [ollama_path, "pull", model],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=OLLAMA_PULL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(
            f"aletheore: 'ollama pull {model}' failed ({type(exc).__name__}); continuing without it",
            file=sys.stderr,
        )
        return False
    if result.returncode != 0:
        print(
            f"aletheore: 'ollama pull {model}' failed: {result.stderr.strip()}",
            file=sys.stderr,
        )
        return False
    print(f"aletheore: pulled '{model}'", file=sys.stderr)
    _verify_ollama_model_digest(model, base_url)
    return True


def _ollama_setup_instructions(model: str, base_url: str) -> str:
    return (
        f"could not reach a local embedding model at {base_url} - Ollama doesn't "
        "appear to be running.\n\n"
        "To use local, private embeddings (nothing leaves your machine):\n"
        "  1. Install Ollama: https://ollama.com/download\n"
        "  2. Start it (it usually starts automatically after install; if not, run "
        "'ollama serve')\n"
        f"  3. Pull the embedding model: 'ollama pull {model}'\n"
        "  4. Run 'aletheore index' again"
    )


def _is_loopback_base_url(base_url: str) -> bool:
    """Whether `base_url` points at this machine itself, not some other
    host on the network.

    Real Flash Review finding on this PR: embed_texts' base_url is a
    fully general parameter (nothing currently exposes overriding it to
    point at a remote Ollama, but the function accepts one, and library
    callers could) - the auto-install/auto-start recovery below only
    ever makes sense for a LOCAL Ollama. Spawning `ollama serve` on this
    machine does nothing to fix a remote host being unreachable; it just
    leaves a pointless, permanently-running local server behind while
    the real problem (a remote outage, a firewall, a typo'd URL) goes
    completely unaddressed.

    "localhost" is checked by name first since it is not a valid input to
    ipaddress.ip_address (it is a hostname, not a literal IP) despite
    universally resolving to a loopback address.
    """
    host = httpx.URL(base_url).host
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# Real download+install time over an ordinary connection - see
# OLLAMA_PULL_TIMEOUT_SECONDS' identical reasoning above: generous rather
# than tight, since failing this just falls back to the same manual
# instructions as before either feature existed.
OLLAMA_INSTALL_TIMEOUT_SECONDS = 300

# How long to wait for a freshly-spawned `ollama serve` to actually bind its
# port and start answering - real-world local startup is sub-second, this is
# headroom for a slow/loaded machine, not an expected wait.
OLLAMA_SERVER_START_TIMEOUT_SECONDS = 30


def _default_confirm_ollama_install() -> bool:
    print(
        "Ollama isn't installed. Aletheore can install it now (via the official "
        "installer at https://ollama.com/install.sh) to run local, private "
        "embeddings - nothing leaves this machine."
    )
    return input("Install Ollama now? [y/N]: ").strip().lower() == "y"


def _try_auto_install_ollama(confirm_fn: Callable[[], bool] | None = None) -> bool:
    """Ollama isn't on PATH at all - offers to run the real, official
    installer Ollama's own docs publish for macOS and Linux
    (https://ollama.com/install.sh), not a guessed command.

    Windows has no equivalent scripted/silent install Ollama documents -
    confirmed by checking their docs, same "verify, don't guess" discipline
    already applied to the digest check above - so this returns False there
    unconditionally, falling through to the existing manual-instructions
    message instead.

    Requires explicit confirmation before running anything: installing
    software on someone's machine is not something this does silently, a
    meaningfully bigger step than the automatic model pull above (which
    only downloads model weights into Ollama's own existing data
    directory, not a system-level install). Returns True only if the
    installer ran successfully AND `ollama` is actually on PATH
    afterward - never assumed from a clean exit code alone.
    """
    if sys.platform not in ("darwin", "linux"):
        return False
    if shutil.which("ollama") is not None:
        return True
    confirm = confirm_fn if confirm_fn is not None else _default_confirm_ollama_install
    if not confirm():
        return False

    print(
        "aletheore: installing Ollama via the official installer "
        "(https://ollama.com/install.sh, this only happens once)...",
        file=sys.stderr,
    )
    try:
        script = httpx.get(
            "https://ollama.com/install.sh", timeout=30.0, follow_redirects=True
        )
        script.raise_for_status()
    except httpx.HTTPError as exc:
        print(
            f"aletheore: could not download Ollama's installer ({type(exc).__name__}); "
            "continuing without it",
            file=sys.stderr,
        )
        return False

    sh_path = shutil.which("sh")
    if sh_path is None:
        print(
            "aletheore: 'sh' isn't on PATH; continuing without installing Ollama",
            file=sys.stderr,
        )
        return False
    try:
        # Bandit B607: use the resolved path, not a bare "sh" name.
        result = subprocess.run(
            [sh_path],
            input=script.text,
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=OLLAMA_INSTALL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(
            f"aletheore: Ollama install failed ({type(exc).__name__}); continuing without it",
            file=sys.stderr,
        )
        return False
    if result.returncode != 0:
        print(f"aletheore: Ollama install failed: {result.stderr.strip()}", file=sys.stderr)
        return False
    if shutil.which("ollama") is None:
        print(
            "aletheore: Ollama's installer exited cleanly but 'ollama' still isn't on "
            "PATH - continuing without it",
            file=sys.stderr,
        )
        return False
    print("aletheore: Ollama installed", file=sys.stderr)
    return True


def _try_auto_start_ollama_server(base_url: str = DEFAULT_EMBEDDING_BASE_URL) -> bool:
    """Ollama is installed but its server isn't reachable at `base_url` - a
    normal state (installed but never launched, or a reboot that didn't
    bring back a manually-started `ollama serve`), not a real failure - so
    start it in the background instead of telling the user to run a
    separate command.

    Started detached so it outlives this specific command rather than
    dying when Aletheore exits. This is deliberate: Aletheore never stops
    a server it starts, here or anywhere else - restarting it for every
    single command would cost real startup latency on any repo the user
    indexes/scans more than once, and there's no way to tell "Aletheore
    started this" apart from "the user was already running it for
    something else" well enough to ever safely kill it.

    "Detached" means something different per platform, both applied here:
    on POSIX, `start_new_session=True` puts the child in its own process
    group and session, so it is not a child of this process in any way
    the OS would clean up together. On Windows, `start_new_session` does
    not exist - the equivalent is `CREATE_NEW_PROCESS_GROUP` (so the
    child does not receive a Ctrl+C/console-close event sent to this
    process's console, which would otherwise kill it right along with
    Aletheore) combined with `CREATE_NO_WINDOW` (ollama.exe is a console-
    subsystem binary; without this it would flash a new console window
    into existence for a server the user never asked to see). These
    Windows flags are the documented `subprocess` constants for exactly
    this "launch a detached background process" case - not independently
    verified on a real Windows machine, unlike the POSIX path, which was.

    Returns True once the server is confirmed actually responding, False
    if `ollama` isn't on PATH, spawning failed, or it never came up within
    OLLAMA_SERVER_START_TIMEOUT_SECONDS - the caller falls back to the
    same unavailable-provider handling as any other failure.
    """
    ollama_path = shutil.which("ollama")
    if ollama_path is None:
        return False
    print(
        "aletheore: Ollama is installed but its server isn't running - starting "
        "'ollama serve' now...",
        file=sys.stderr,
    )
    try:
        popen_kwargs: dict = {}
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
            )
        else:
            popen_kwargs["start_new_session"] = True
        # Bandit B607: use the resolved path, not a bare "ollama" name.
        subprocess.Popen(
            [ollama_path, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            **popen_kwargs,
        )
    except OSError as exc:
        print(
            f"aletheore: could not start 'ollama serve' ({type(exc).__name__}); "
            "continuing without it",
            file=sys.stderr,
        )
        return False

    # base_url is the OpenAI-compatible path (".../v1"); polled against
    # Ollama's own native API root instead, matching
    # _verify_ollama_model_digest's identical reasoning above.
    native_root = base_url.rstrip("/").removesuffix("/v1")
    deadline = time.monotonic() + OLLAMA_SERVER_START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        try:
            response = httpx.get(f"{native_root}/api/tags", timeout=2.0)
            if response.status_code == 200:
                print("aletheore: Ollama server is up", file=sys.stderr)
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    print(
        f"aletheore: 'ollama serve' didn't respond within "
        f"{OLLAMA_SERVER_START_TIMEOUT_SECONDS}s - continuing without it",
        file=sys.stderr,
    )
    return False


def embed_texts(
    texts: list[str],
    base_url: str = DEFAULT_EMBEDDING_BASE_URL,
    model: str = DEFAULT_EMBEDDING_MODEL,
    credentials_path: Path = DEFAULT_CREDENTIALS_PATH,
    confirm_fn: Callable[[], bool] | None = None,
    ollama_install_confirm_fn: Callable[[], bool] | None = None,
) -> list[list[float]]:
    # Imported here, not at module level: the `openai` SDK costs ~0.4s to import
    # and most CLI commands never embed anything.
    from openai import APIConnectionError, NotFoundError, OpenAI

    client = OpenAI(base_url=base_url, api_key="not-needed")
    try:
        response = client.embeddings.create(model=model, input=texts)
        return [item.embedding for item in response.data]
    except Exception as ollama_exc:
        if isinstance(ollama_exc, APIConnectionError) and _is_loopback_base_url(base_url):
            if shutil.which("ollama") is None:
                _try_auto_install_ollama(ollama_install_confirm_fn)
            if shutil.which("ollama") is not None and _try_auto_start_ollama_server(base_url):
                try:
                    response = client.embeddings.create(model=model, input=texts)
                    return [item.embedding for item in response.data]
                except Exception as retry_exc:  # noqa: BLE001
                    # Replaces the original for every message/chain below,
                    # same reasoning as the auto-pull retry further down -
                    # this could now be NotFoundError (server just started
                    # or installed fresh, model not pulled yet), which
                    # falls through to that exact handling next.
                    ollama_exc = retry_exc

        if isinstance(ollama_exc, NotFoundError) and _try_auto_pull_ollama_model(model, base_url):
            try:
                response = client.embeddings.create(model=model, input=texts)
                return [item.embedding for item in response.data]
            except Exception as retry_exc:  # noqa: BLE001
                # Replaces the original for every message/chain below - the
                # pull succeeded but the retry still failed for some other
                # reason, so that's the failure actually worth reporting.
                ollama_exc = retry_exc

        if isinstance(ollama_exc, APIConnectionError):
            ollama_hint = _ollama_setup_instructions(model, base_url)
        else:
            ollama_hint = (
                f"could not reach embedding model '{model}' at {base_url} "
                f"({type(ollama_exc).__name__}) - try 'ollama pull {model}' and confirm "
                "ollama is running"
            )
        if not has_api_key("OPENAI_API_KEY", "OpenAI", credentials_path):
            raise EmbeddingProviderUnavailableError(ollama_hint) from ollama_exc

        if not sys.stdin.isatty():
            raise EmbeddingProviderUnavailableError(
                f"{ollama_hint}. An OPENAI_API_KEY is configured and could be used as a "
                "fallback, but this isn't an interactive terminal, so Aletheore won't send "
                "code to OpenAI without being asked - run this from a real terminal to be "
                "prompted."
            ) from ollama_exc

        confirm = confirm_fn if confirm_fn is not None else _default_confirm_openai_fallback
        if not confirm():
            raise EmbeddingProviderUnavailableError(
                "Ollama is unavailable and the OpenAI embeddings fallback was declined - "
                "no data was sent."
            ) from ollama_exc

        api_key = get_api_key("OPENAI_API_KEY", "OpenAI", credentials_path)
        openai_client = OpenAI(base_url=OPENAI_EMBEDDING_BASE_URL, api_key=api_key)
        try:
            response = openai_client.embeddings.create(
                model=OPENAI_EMBEDDING_MODEL, input=texts
            )
        except Exception as openai_exc:
            raise EmbeddingProviderUnavailableError(
                f"Ollama unavailable ({type(ollama_exc).__name__}) and OpenAI embeddings "
                f"also failed ({type(openai_exc).__name__}) - confirm ollama is running or "
                "OPENAI_API_KEY is valid"
            ) from openai_exc
        return [item.embedding for item in response.data]


def _escape_sql_literal(value: str) -> str:
    """Single quotes doubled, for a value going into a LanceDB where clause.

    The value reaches here from an MCP tool argument, so it is caller-
    supplied even though the caller is usually an agent rather than a person.
    """
    return value.replace("'", "''")


# Chunks per embedding request. One request for the whole repo is what the
# code did before, and it fails: Ollama returned
# `Post "/tokenize": EOF` on a 1,535-chunk repo while 634 and 510 both
# succeeded, so the ceiling sits inside the range of ordinary repositories
# and indexing died outright rather than running slowly.
#
# 200 rather than as-large-as-works: measured throughput is flat from 200
# upward (16.1 ms/chunk at 200, 16.0 at 500), so a bigger batch buys nothing
# and only moves the failure point back to where the next-larger repo finds
# it.
EMBED_BATCH_SIZE = 200

# Hosted batches were bounded by characters as well as by count, because
# the hosted embedder's real cost is per token while EMBED_BATCH_SIZE was
# tuned against Ollama, where it is per request. That char cap went through
# eight recalibrations (20,000 -> 130,000 -> 60,000 -> 100,000 -> 180,000
# -> 120,000, see git history on this comment) chasing a moving target: a
# chars-per-token ratio that varies 2.564-4.08 across real corpora, so any
# single ratio either wastes margin on dense corpora or risks the 120s
# embeddings_api timeout on sparse ones. The last recalibration (see git
# history) simulated real batches against jina-embeddings-v2-base-code's
# actual tokenizer and confirmed the char cap was letting through batches
# up to 59,895 tokens against a derived-safe 50,000-token target - the
# fix flagged since #262 was always to stop guessing the ratio and count
# real tokens client-side. That's what this does now: HOSTED_EMBED_MAX_TOKENS
# is that same measured-safe 50,000-token target (~41% margin against the
# 120s timeout at the ~669 tok/s throughput measured in the char-cap
# history above), and _hosted_batches bins on tokenizers.Tokenizer's real
# per-chunk counts instead of an assumed ratio.
HOSTED_EMBED_MAX_TOKENS = int(os.environ.get("ALETHEORE_HOSTED_EMBED_MAX_TOKENS", "50000"))

_HOSTED_TOKENIZER_PATH = Path(__file__).resolve().parent / "data" / "jina_v2_base_code_tokenizer.json"
_hosted_tokenizer_cache: Tokenizer | None = None

def _default_confirm_hosted_embedding() -> bool:
    return input("Continue with hosted embeddings? [y/N]: ").strip().lower() == "y"


# Once per process: an index build (or watch-mode re-index) asks, and shows
# the disclosure, exactly once - not on every batch, and not once per
# rebuild in a long-running `aletheore watch` loop. None means "not decided
# yet this process"; True/False is the cached answer.
_hosted_embedding_confirmed: bool | None = None


def _confirm_hosted_embedding(confirm_fn: Callable[[], bool] | None = None, *, already_consented: bool = False) -> bool:
    """Gate that must return True before the first repository code chunk is
    sent to Aletheore's hosted embedding endpoint.

    Previously this only ever printed HOSTED_EMBEDDINGS_DISCLOSURE as a
    passive, one-time notice: a saved ALETHEORE_API_TOKEN silently switched
    'aletheore index' to upload source code, with no way to say no -
    unlike the OpenAI-fallback gate below (_default_confirm_openai_fallback),
    which blocks for a real yes/no before sending anything there. This
    closes that gap the same way, for the same reason.

    already_consented: True when the caller already obtained consent through
    a different, appropriate channel - specifically MCP's own EFFECT_EXTERNAL
    permission grant (see mcp_server.py's TOOL_REQUIRED_EFFECTS) - and this
    gate should pass without prompting or inspecting stdin at all.

    Otherwise only blocks on a real interactive terminal (`sys.stdin.isatty()`).
    A non-tty stdin with no `already_consented` channel declines rather than
    auto-approving. Flash Review catch: this used to treat *any* non-tty
    stdin as proof the caller's `allow_hosted` reflected consent from
    elsewhere, but the plain CLI path (`aletheore index`) always defaults
    `allow_hosted` to True and has no other consent channel - a human
    running it with piped or redirected stdin (common in scripts, cron,
    `| tee`, even though a human still started it) got silently
    auto-approved with no real opportunity to decline. Calling input()
    against a non-tty stdin would also hang forever on a closed pipe or
    corrupt the MCP server's own protocol framing on stdout/stdin, so a
    non-tty, non-already-consented caller fails closed (declines, falls
    back to the local provider - see _embed_in_batches) instead.

    Asked at most once per process and cached: a decision must hold for
    every later batch of the same `aletheore index` run, or every later
    rebuild of a long-running `aletheore watch` loop, not re-prompt each
    time.
    """
    global _hosted_embedding_confirmed
    if _hosted_embedding_confirmed is not None:
        return _hosted_embedding_confirmed
    # stderr, never stdout: the MCP server speaks its protocol over stdout. Printed before the
    # already_consented/tty branches below, same as before this gate existed - already_consented
    # (and the old non-tty auto-approve it replaces) skips asking, never skips disclosing.
    print(f"aletheore: {HOSTED_EMBEDDINGS_DISCLOSURE}", file=sys.stderr)
    if already_consented:
        _hosted_embedding_confirmed = True
        return True
    if not sys.stdin.isatty():
        _hosted_embedding_confirmed = False
        return False
    confirm = confirm_fn if confirm_fn is not None else _default_confirm_hosted_embedding
    _hosted_embedding_confirmed = confirm()
    return _hosted_embedding_confirmed


def _hosted_tokenizer() -> Tokenizer:
    """Lazily load jina-embeddings-v2-base-code's real WordPiece tokenizer.

    Bundled as package data (see pyproject.toml) rather than fetched from
    HuggingFace Hub at runtime, so indexing gains no new network dependency.
    Cached at module level: real per-chunk tokenization is called once per
    hosted index build, and Tokenizer.from_file() re-parses the full
    ~2.4MB vocab/merges file on every call otherwise.
    """
    global _hosted_tokenizer_cache
    if _hosted_tokenizer_cache is None:
        _hosted_tokenizer_cache = Tokenizer.from_file(str(_HOSTED_TOKENIZER_PATH))
    return _hosted_tokenizer_cache


def _hosted_batches(texts: list[str], batch_size: int) -> list[tuple[int, int]]:
    """(start, end) spans respecting both the count and token caps.

    A single text longer than the token cap still goes out on its own
    rather than being dropped or split: chunks are already truncated upstream
    (_truncate_for_embedding), so this only ever fires on a pathological
    input, and embedding it slowly beats not embedding it at all.

    Tokenizes everything up front via encode_batch rather than one encode()
    call per text - measured ~4.4x faster (0.062ms/chunk vs 0.271ms/chunk)
    and tokenization is single-digit milliseconds total even on a large
    repo, negligible next to the network-bound embedding calls this exists
    to batch for.
    """
    token_counts = [len(e.ids) for e in _hosted_tokenizer().encode_batch(texts)]
    spans: list[tuple[int, int]] = []
    start = 0
    while start < len(texts):
        end = start
        tokens = 0
        while end < len(texts):
            if end > start and (end - start >= batch_size or tokens + token_counts[end] > HOSTED_EMBED_MAX_TOKENS):
                break
            tokens += token_counts[end]
            end += 1
        spans.append((start, end))
        start = end
    return spans


def _embed_in_batches(
    texts: list[str],
    batch_size: int = EMBED_BATCH_SIZE,
    repo_id: str | None = None,
    allow_hosted: bool = True,
    on_progress: Callable[[int, int], None] | None = None,
    is_query: bool = False,
    confirm_fn: Callable[[], bool] | None = None,
    already_consented: bool = False,
) -> tuple[list[list[float]], str]:
    """Embed everything, preferring Aletheore's endpoint when entitled.

    Returns (vectors, embedder). embedder labels which provider actually
    produced them - "hosted:<model>" or "local:<model>" - so a caller can
    stamp it into the index and later detect a provider swap even when the
    old and new dimensions happen to match (see IndexDimensionMismatchError:
    Ollama's nomic-embed-text and the hosted jina-embeddings-v2-base-code
    both embed to 768 dimensions from unrelated vector spaces, so dimension
    alone cannot tell them apart).

    Hosted first, then local, and never the reverse: someone paying for
    hosted embeddings should not silently have their code sent to their own
    OpenAI account instead.

    The fallback is only allowed before the first batch succeeds. After that,
    switching providers mid-run would mix vectors with different dimensions
    in a single index, which LanceDB rejects outright - so a hosted failure
    partway through is raised rather than worked around. A
    half-built index that errors is recoverable; one built from two models
    is not.

    repo_id: forwarded to embed_texts_hosted so the hosted rate limit can be
    keyed per repo rather than per installation - see _repo_id.

    is_query: the text is a search query, not repository code. Only code
    chunks trigger the hosted-upload notice, and it must not depend on how
    many chunks there are: a one-chunk repo, or the single changed chunk of a
    watch-mode re-index, uploads source code just as a large build does.

    allow_hosted: the caller's consent to transmit this repository's code to
    Aletheore's hosted embedding endpoint. Defaults to True to preserve the
    CLI's existing interactive behavior. MCP's aletheore_index tool passes
    False unless the operator has explicitly permitted EFFECT_EXTERNAL (see
    mcp_server.py's consent model) - MCP tool calls are always
    non-interactive, so there is no equivalent of embed_texts's isatty()
    prompt available to ask for consent in the moment.

    on_progress: called as (chunks_embedded, total_chunks) after each batch,
    for callers that want to show something better than silence on a run
    that can take over an hour on a large repo (thrift: 553 sequential
    hosted batches at the old char cap). None by default so non-interactive
    callers (MCP, watch mode) see no behavior change.

    confirm_fn: overrides the default interactive yes/no prompt shown before
    the first code chunk is uploaded (see _confirm_hosted_embedding). Only
    consulted on a real terminal; a test double for non-interactive callers.

    already_consented: forwarded to _confirm_hosted_embedding - True only
    when `allow_hosted` itself already reflects a real consent decision made
    through another channel (MCP's EFFECT_EXTERNAL grant), not the CLI's
    bare default.
    """
    token = get_api_key(
        "ALETHEORE_API_TOKEN", "aletheore-managed-audit", prompt_fn=lambda _: ""
    )
    use_hosted = bool(token) and allow_hosted
    # Code chunks, not a search query. Decided by what the text is, not by how many
    # texts there are (see is_query above).
    if use_hosted and texts and not is_query and not _confirm_hosted_embedding(
        confirm_fn, already_consented=already_consented
    ):
        use_hosted = False
        # "trying" the local provider, not "using" it: this prints before the local
        # embed call runs, and that call can still fail (no Ollama, no OpenAI fallback) -
        # the only part of this message guaranteed true at the point it's printed is the
        # privacy claim, so the wording must not assert an outcome that hasn't happened yet.
        print(
            "aletheore: hosted embeddings declined - no repository code was sent; "
            "trying the local provider next",
            file=sys.stderr,
        )
    if token and not allow_hosted:
        print(
            "aletheore: hosted embeddings available but not permitted in this "
            "context; using local provider",
            file=sys.stderr,
        )

    total = len(texts)
    if total == 0:
        return [], f"local:{DEFAULT_EMBEDDING_MODEL}"

    spans = _hosted_batches(texts, batch_size) if use_hosted else [
        (s, min(s + batch_size, len(texts))) for s in range(0, len(texts), batch_size)
    ]

    # Embed first batch sequentially to settle the provider.
    first_start, first_end = spans[0]
    first_batch = texts[first_start:first_end]
    vectors: list[list[float]] = []

    if use_hosted:
        try:
            vectors.extend(embed_texts_hosted(first_batch, token, repo_id=repo_id))
            embedder = f"hosted:{HOSTED_EMBEDDING_MODEL}"
            if on_progress is not None:
                on_progress(len(vectors), total)
        except HostedEmbeddingUnavailableError as exc:
            # First batch failed on hosted - fall back to local for all batches.
            print(f"aletheore: hosted embeddings unavailable ({exc}); using local provider")
            use_hosted = False
            vectors.extend(embed_texts(first_batch))
            embedder = f"local:{DEFAULT_EMBEDDING_MODEL}"
            if on_progress is not None:
                on_progress(len(vectors), total)
    else:
        vectors.extend(embed_texts(first_batch))
        embedder = f"local:{DEFAULT_EMBEDDING_MODEL}"
        if on_progress is not None:
            on_progress(len(vectors), total)

    # Remaining batches: run in parallel with the settled provider.
    if use_hosted:
        remaining_spans = spans[1:]
    else:
        # A hosted batch can be smaller than batch_size because of its token
        # cap. If that first batch falls back to the local provider, rebuild
        # the remaining spans using the local count-based contract instead of
        # sending hosted-shaped oversized batches to the local endpoint.
        remaining_spans = [
            (start, min(start + batch_size, total))
            for start in range(first_end, total, batch_size)
        ]
    if not remaining_spans:
        return vectors, embedder

    # Worker count: env var, else 4 hosted, 1 local. Ollama serves one slot, and
    # two concurrent local requests crashed its runner (measured).
    try:
        workers = int(os.environ.get("ALETHEORE_EMBED_WORKERS", "0"))
        if workers < 1:
            workers = 4 if use_hosted else 1
    except ValueError:
        workers = 4 if use_hosted else 1

    # Prepare batches with their original indices to preserve order.
    batch_args: list[tuple[int, list[str]]] = []
    for i, (start, end) in enumerate(remaining_spans):
        batch_args.append((i, texts[start:end]))

    def embed_batch(indexed_batch: tuple[int, list[str]]) -> tuple[int, list[list[float]]]:
        idx, batch = indexed_batch
        if use_hosted:
            return idx, embed_texts_hosted(batch, token, repo_id=repo_id)
        return idx, embed_texts(batch)

    # Results land by batch index so output order matches input order no
    # matter which request finishes first; progress ticks as each completes.
    results: list[list[list[float]] | None] = [None] * len(batch_args)
    done_count = len(vectors)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(embed_batch, arg) for arg in batch_args]
        try:
            for fut in concurrent.futures.as_completed(futures):
                idx, batch_vectors = fut.result()
                results[idx] = batch_vectors
                done_count += len(batch_vectors)
                if on_progress is not None:
                    on_progress(done_count, total)
        except BaseException:
            for f in futures:
                f.cancel()
            raise
    for batch_vectors in results:
        vectors.extend(batch_vectors)

    return vectors, embedder


def _index_path(repo_path: Path) -> Path:
    return repo_path / ".aletheore" / INDEX_DIRNAME


def _chunk_hash(text: str) -> str:
    """Content hash of a chunk's embedded text.

    Keyed on the text actually sent to the model, not the file or the symbol
    name, because that is exactly what determines the vector. A symbol that
    moves down a file without changing keeps its hash and its vector; one
    whose body changes gets a new hash and is re-embedded. Renaming the
    symbol changes the header line inside `text`, so it correctly misses.
    """
    return hashlib.blake2b(text.encode("utf-8"), digest_size=16).hexdigest()


def _reusable_vectors(index_path: Path) -> tuple[dict[str, list[float]], str | None]:
    """chunk_hash -> vector, plus the embedder that produced them, from the
    existing index if there is one.

    The embedder is None for an index written before that column existed -
    the caller cannot verify it against anything, so it re-embeds rather
    than guessing, the same conservative default as an unreadable index.

    Best-effort: any failure to read the previous index (missing, corrupt,
    or written before chunk_hash existed) just means everything is embedded
    fresh, which is the old behavior rather than an error.
    """
    if not index_path.exists():
        return {}, None
    try:
        import numpy as np  # imported here: lancedb already needs it, and this keeps module import light

        table = lancedb.connect(str(index_path)).open_table(TABLE_NAME)
        # Projected to the three columns this needs, not every column in the
        # table (notably "text" - the full chunk source, the largest column
        # by far): a full-repo index rebuild otherwise reads back the entire
        # previous table's text just to discard it, doubling the bytes moved
        # for no reason. limit(None) turns off search()'s default top-k cap
        # so this still returns every row, not just the first page.
        #
        # Read as Arrow, not .to_list(): a Python list of floats costs about 8x the float32 data (1 GB per 40,000
        # chunks of 768 dimensions: about 4 GB for Apache Camel on every re-index). The vectors stay one float32 block
        # and each hash maps to a view of its row.
        arrow = table.search().select(["chunk_hash", "vector", "embedder"]).limit(None).to_arrow()
        hashes = arrow.column("chunk_hash").to_pylist()
        embedders = arrow.column("embedder").to_pylist() if "embedder" in arrow.column_names else []
        vector_column = arrow.column("vector").combine_chunks()
        count = len(hashes)
        if count:
            matrix = np.asarray(vector_column.values, dtype=np.float32).reshape(count, -1)
        vectors = {chunk_hash: matrix[row] for row, chunk_hash in enumerate(hashes) if chunk_hash}
        embedder = next((value for value in embedders if value), None)
        return vectors, embedder
    except Exception:  # noqa: BLE001
        return {}, None


def _reused_or_fresh(reusable: dict, fresh: dict, chunk_hash: str):
    """The stored vector for a chunk, else the freshly embedded one. An explicit None test: a stored vector can be a
    numpy row, whose truth value is an error."""
    vector = reusable.get(chunk_hash)
    return fresh[chunk_hash] if vector is None else vector


def _embed_stale_by_hash(
    stale: list[dict],
    repo_id: str | None = None,
    allow_hosted: bool = True,
    on_progress: Callable[[int, int], None] | None = None,
    already_consented: bool = False,
) -> tuple[dict[str, list[float]], str]:
    stale_by_hash = {chunk["chunk_hash"]: chunk["text"] for chunk in stale}
    stale_hashes = list(stale_by_hash)
    fresh_vectors, embedder = _embed_in_batches(
        [stale_by_hash[chunk_hash] for chunk_hash in stale_hashes],
        repo_id=repo_id,
        allow_hosted=allow_hosted,
        on_progress=on_progress,
        already_consented=already_consented,
    )
    return dict(zip(stale_hashes, fresh_vectors)), embedder


def _write_keyword_index(index_path: Path, chunks: list[dict]) -> None:
    """Write the vector-free, keyword-only table a search can fall back to.

    Chunk text and metadata are known before any embedding call, so this
    makes a repo searchable in seconds while the vectors are still building.
    Deliberately no "vector" column: this table exists to be searched by
    full-text alone, and it is dropped once the real index lands.
    """
    rows = [
        {key: value for key, value in chunk.items() if key not in ("vector", "embedder")}
        for chunk in chunks
    ]
    db = lancedb.connect(str(index_path))
    table = db.create_table(FTS_TABLE_NAME, data=rows, mode="overwrite")
    # Same best-effort contract as the full table's index below: without it
    # this table still exists, it just cannot answer a keyword query.
    from lancedb.index import FTS

    try:
        table.create_index("text", config=FTS(), replace=True)
    except Exception as exc:  # noqa: BLE001 - any backend failure degrades, never fails the build
        logger.warning("keyword index FTS creation failed; keyword search remains available: %s", exc)


def build_index(
    repo_path: Path,
    evidence: dict,
    allow_hosted: bool = True,
    on_progress: Callable[[int, int], None] | None = None,
    already_consented: bool = False,
) -> int:
    chunks = build_chunks(evidence, repo_path)
    if not chunks:
        return 0

    for chunk in chunks:
        chunk["chunk_hash"] = _chunk_hash(chunk["text"])

    # Keyword-only index first, before the embedding calls below - embedding
    # a large repo takes minutes, and without this nothing is searchable
    # until the very last write. If the build raises partway through, this
    # table is what remains and search_index falls back to it.
    index_path = _index_path(repo_path)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    _write_keyword_index(index_path, chunks)

    # Embedding is the whole cost of indexing - 16-80 ms per chunk against
    # microseconds for everything else - so the only optimization that
    # matters is not embedding a chunk whose text has not changed. Editing
    # one file in a 634-chunk repo re-embeds that file's chunks and reuses
    # the rest, turning a 50-second rebuild into a sub-second one.
    #
    # The table is still rewritten wholesale. That is deliberate: rewriting
    # is cheap, and it deletes rows for chunks that no longer exist for
    # free, where an upsert would leave a deleted function searchable
    # forever.
    reusable, reusable_embedder = _reusable_vectors(index_path)
    stale = [chunk for chunk in chunks if chunk["chunk_hash"] not in reusable]
    repo = _repo_id(repo_path)
    fresh, current_embedder = _embed_stale_by_hash(
        stale, repo_id=repo, allow_hosted=allow_hosted, on_progress=on_progress, already_consented=already_consented
    )
    fresh_vectors = list(fresh.values())

    # Vectors from two different embedding models cannot share an index -
    # LanceDB rejects mixed dimensions outright with "Vector column 'vector'
    # has variable length vectors". Reproduced directly: index with
    # Ollama, lose Ollama, and the next build crashed on the fallback rather
    # than degrading.
    #
    # A provider change therefore invalidates the whole cache and re-embeds
    # from scratch, which is the correct answer anyway: the old vectors are
    # not comparable to the new ones, so keeping them would return nonsense
    # rankings even if the write succeeded.
    #
    # Checked on both dimension AND embedder identity. Dimension alone is
    # not sufficient: Ollama's nomic-embed-text and the hosted
    # jina-embeddings-v2-base-code both produce 768-dim vectors from
    # unrelated vector spaces, so a repo indexed locally and then rebuilt
    # against the hosted provider (or the reverse) passed the old
    # dimension-only check and silently kept comparing incompatible
    # vectors - reproduced directly, see this file's git history.
    #
    # This has to run even when stale is empty. If every chunk's hash
    # already matches the previous index, that's the "rebuild with no
    # changes" case the incremental-indexing benchmark above measured at
    # 0.2s - but the provider can still have changed underneath it with zero
    # code changes in between (this is precisely "index with Ollama, lose
    # Ollama": nothing edited, only the available provider). With
    # fresh_vectors empty there's nothing to compare reusable's dimension or
    # embedder against, so a one-item probe embed establishes both.
    # Reproduced without this: the table silently kept 768-dim rows, and the
    # next search() crashed on the mismatch between the table and the
    # freshly-embedded 1536-dim query vector instead of degrading.
    if reusable:
        if fresh_vectors:
            current_dimension = len(fresh_vectors[0])
        else:
            probe_vectors, current_embedder = _embed_in_batches(
                [chunks[0]["text"]], repo_id=repo, allow_hosted=allow_hosted, already_consented=already_consented
            )
            current_dimension = len(probe_vectors[0])
            # The probe above already paid to embed chunks[0] under
            # whatever provider is live right now. Seed `fresh` with that
            # vector so that if a provider mismatch is found below, the
            # "missing" re-embed excludes chunks[0] instead of paying for
            # it a second time - the zero-stale sibling of the
            # fresh-and-missing case just below, which already avoids
            # re-embedding chunks that got embedded above. Without this,
            # the "lost the provider, nothing edited" rebuild (stale empty)
            # embedded chunks[0]'s text twice: once here, once again via
            # the elif missing: full re-embed.
            fresh = {chunks[0]["chunk_hash"]: probe_vectors[0]}
        reused_dimensions = {len(vector) for vector in reusable.values()}
        if reused_dimensions != {current_dimension} or reusable_embedder != current_embedder:
            reusable = {}
            # The chunks already embedded above used the current provider, so
            # only the chunks that were being reused need embedding now -
            # re-embedding everything pays (metered, for hosted) twice for
            # the stale ones.
            missing = [chunk for chunk in chunks if chunk["chunk_hash"] not in fresh]
            if fresh and missing:
                extra, extra_embedder = _embed_stale_by_hash(
                    missing, repo_id=repo, allow_hosted=allow_hosted, on_progress=on_progress,
                    already_consented=already_consented,
                )
                if extra_embedder == current_embedder:
                    fresh = {**fresh, **extra}
                else:
                    # Provider changed again mid-rebuild: the two halves are
                    # not comparable, so redo everything with one provider.
                    fresh, current_embedder = _embed_stale_by_hash(
                        chunks, repo_id=repo, allow_hosted=allow_hosted, on_progress=on_progress,
                        already_consented=already_consented,
                    )
            elif missing:
                fresh, current_embedder = _embed_stale_by_hash(
                    chunks, repo_id=repo, allow_hosted=allow_hosted, on_progress=on_progress,
                    already_consented=already_consented,
                )

    rows = [
        {
            **chunk,
            "vector": _reused_or_fresh(reusable, fresh, chunk["chunk_hash"]),
            "embedder": current_embedder,
        }
        for chunk in chunks
    ]

    index_path.parent.mkdir(parents=True, exist_ok=True)
    db = lancedb.connect(str(index_path))
    table = db.create_table(TABLE_NAME, data=rows, mode="overwrite")
    # A full-text index beside the vectors, so search can match an exact
    # identifier as well as a meaning. Measured on Flask, full-text alone
    # beat embeddings on top-1 (80% vs 65%) because those questions used
    # Flask's own public vocabulary - url_for, blueprint, jinja - which
    # appears literally in the source. On this repo the ordering reversed
    # (64% vs 77%), because its questions are conceptual and the answer
    # lives in prose docstrings. Neither wins outright, which is the
    # argument for keeping both rather than picking one.
    #
    # Best-effort: an index that fails to build costs the exact-identifier
    # half of search, not the search itself (see _fts_candidates).
    from lancedb.index import FTS

    try:
        table.create_index("text", config=FTS(), replace=True)
    except Exception:  # noqa: BLE001 - any backend failure degrades, never fails the build
        logger.debug(
            "Could not create the full-text index for %s; vector search remains available",
            index_path,
            exc_info=True,
        )
    # The real table is now complete, so the keyword-only stand-in has done
    # its job. Best-effort: a leftover _fts table is harmless (search prefers
    # the full table whenever it opens successfully) and never worth failing
    # a finished build over.
    try:
        db.drop_table(FTS_TABLE_NAME)
    except IndexDimensionMismatchError:
        # A keyword table is a valid fallback only when the vector table is
        # absent or temporarily unreadable. A dimension mismatch is a real
        # index/provider incompatibility and must reach the CLI's dedicated
        # error handling instead of being mislabeled as "embeddings building".
        raise
    except Exception:  # noqa: BLE001
        logger.debug(
            "Could not remove the temporary keyword index at %s after the full build",
            index_path,
            exc_info=True,
        )
    return len(rows)


# In-process cache of opened table handles, keyed by index path - open_index
# used to reconnect() and open_table() from disk on every single call,
# including from a long-lived process (the MCP server especially) that
# calls it once per query. checkout_latest() is LanceDB's own supported way
# to refresh an already-open handle to the newest version in place, and is
# cheap where a full reconnect isn't. Verified empirically that it sees a
# full mode="overwrite" rebuild done through an entirely separate
# connection (exactly what build_index does): open a handle, overwrite the
# table via a second connection, call checkout_latest() on the first
# handle, and the new rows are there - not just an update through the same
# handle. Locked because the MCP server can serve concurrent tool calls.
_TABLE_CACHE: dict[str, object] = {}
_table_cache_lock = threading.Lock()


def open_index(repo_path: Path):
    index_path = _index_path(repo_path)
    if not index_path.exists():
        raise IndexNotFoundError(
            f"no index found at {index_path} - run 'aletheore index {repo_path}' first"
        )
    key = str(index_path)
    # The whole check-then-act sequence has to be one critical section, not
    # a lock around the dict read and a separate one around the dict write:
    # split that way, concurrent callers can all see a cache miss before
    # any of them stores a handle, each does its own full reconnect, and
    # whichever finishes last "wins" the cache slot while the others still
    # return their own distinct (and now orphaned) table object - the exact
    # race this lock exists to prevent, caught by a real concurrent-callers
    # test, not assumed away.
    with _table_cache_lock:
        table = _TABLE_CACHE.get(key)
        if table is not None:
            try:
                table.checkout_latest()
                return table
            except Exception:  # noqa: BLE001
                # The cached handle itself is broken (not just stale data)
                # - drop it and fall through to a full reconnect rather
                # than raise from what a caller has every reason to expect
                # is a cheap, side-effect-free cache hit.
                _TABLE_CACHE.pop(key, None)
        db = lancedb.connect(str(index_path))
        table = db.open_table(TABLE_NAME)
        _TABLE_CACHE[key] = table
        return table


def _open_fts_table(repo_path: Path):
    """The keyword-only table build_index writes before embedding, or None.

    Best-effort: a missing index directory, a missing table, or a corrupt
    one all mean "no keyword-only fallback", which is exactly the state
    search_index handled before this table existed.
    """
    index_path = _index_path(repo_path)
    if not index_path.exists():
        return None
    try:
        return lancedb.connect(str(index_path)).open_table(FTS_TABLE_NAME)
    except Exception:  # noqa: BLE001
        return None


# How many chunks one file may contribute to a single result set, and how
# far past k to look when enforcing that.
#
# A large class-per-file (Flask's app.py, this repo's graph.py) has dozens of
# symbol chunks, all plausibly related to any question about that area, so it
# can take every slot and leave the answer invisible. Measured on Flask:
# app.py and sansio/app.py were 16% of chunks and took three of the four
# top-5 misses, and one query returned sansio/blueprints.py twice.
#
# Two rather than one: a file's module chunk plus its most relevant symbol is
# a genuinely useful pair, and cutting to one would discard the symbol that
# actually answers the question in favour of the overview.
MAX_CHUNKS_PER_FILE = 2
_OVERFETCH_FACTOR = 4


# Reciprocal-rank fusion constant. 60 is the value from the original RRF
# paper and the one every implementation uses; it damps the difference
# between rank 1 and rank 2 enough that neither retriever's top hit can
# dominate the other's outright.
_RRF_K = 60

# A demotion, not an exclusion, for a chunk from a declaration-only file (an
# interface, a .d.ts, a header with only prototypes) - see
# _is_declaration_only_file. Applied as a rank penalty rather than a flat
# score multiplier so a declaration-only hit competes on the same terms as
# a genuinely closer one: ranked far enough ahead of everything else, it
# still wins, and when nothing else matches at all it is still the only
# thing to return - unlike a test path, which build_chunks excludes
# outright, an interface is legitimately the answer to "where is the
# contract for X defined?".
_DECLARATION_ONLY_RANK_PENALTY = 8

# Directories holding documentation, demos or benchmarks rather than the
# library itself. Same principle as _is_test_path one step wider: nobody
# asking "where is X implemented" wants the documentation site that
# describes X, or the benchmark that times it.
#
# Measured across seven corpora: colinhacks/zod spent 28% of its top-5 slots
# outside packages/zod (its docs site and benchmark package) and google/gson
# 21% outside gson/src/main (proto, metrics, extras), while single-module
# repositories spent 0-7%. Demoting these lifts gson top-1 33.3% -> 40.0% and
# flask 68.8% -> 71.9%, with no corpus regressing on any metric.
_AUX_DIR_MARKERS = frozenset({
    "docs", "doc", "website", "site", "examples", "example", "samples",
    "sample", "demo", "demos", "playground", "benchmark", "benchmarks",
    "bench", "perf", "metrics", "fixtures", "e2e",
})

# A demotion rather than an exclusion, for the same reason interfaces are
# demoted rather than dropped: an examples/ directory is occasionally the only
# place a feature is shown, and should still be reachable when nothing else
# matches.
_AUXILIARY_RANK_PENALTY = 8

# Analogous to _AUXILIARY_RANK_PENALTY, and deliberately a little higher: an
# examples/ file occasionally IS the only place a feature is shown (worth
# demoting, not excluding), but a pure re-export has essentially never been
# the chunk a real question was looking for.
_BARREL_OR_REEXPORT_RANK_PENALTY = 10

# A property or field competes with the type it is declared as. "Where is
# AutoMapper's PropertyMap defined?" should reach the file declaring `class
# PropertyMap`, not one of the files holding a `PropertyMap` property - but
# the member's chunk is short and name-dominated, so it embeds closer to the
# bare name than the declaration's own larger chunk does. Same demotion
# shape as the two above, and for the same reason it is a demotion: a member
# is occasionally the only place a behaviour appears, and the general regime
# reaches two AutoMapper files through nothing else.
#
# Deliberately smaller than the 8 above. Those demote a whole class of file
# that is usually not the answer at all - an interface, a docs directory. A
# member is normally part of the right file, so it needs a tie-break, not a
# banishment. Measured on AutoMapper against master, indexing members with no
# penalty costs 13.4 points of vocabulary top-1; at 2 it costs 6.7 while
# keeping the general regime's whole gain (top-1 6.7% -> 13.3%, top-3 20.0%
# -> 26.7%, top-5 33.3% -> 40.0%). 12 is already too blunt - it drops general
# top-1 back to master's 6.7%. Values 2 and 4 measured identically on every
# top-k; 2 is chosen on the reasoning above, not because it won a sweep,
# since a sweep over one 30-question corpus is tuning on the test set.
_MEMBER_RANK_PENALTY = 2


def _is_auxiliary_path(module_path: str) -> bool:
    """Whether a path is documentation, a demo or a benchmark."""
    return any(part.lower() in _AUX_DIR_MARKERS for part in module_path.split("/")[:-1])



def _rrf_fuse(vector_hits: list[dict], text_hits: list[dict]) -> list[dict]:
    """Interleave two ranked lists by reciprocal rank.

    Fusion is on rank, not score, because the two are not comparable -
    vector search returns an L2 distance and full-text returns a BM25
    relevance, on different scales with opposite polarity. Rank is the only
    thing both agree on.

    Equal weight. Weighting full-text higher was measured and helps the repo
    whose questions use its own public vocabulary while hurting the one
    whose answers live in prose, so there is no weighting that is right for
    both - and the caller does not know which kind of repo they have.
    """
    scores: dict[tuple, float] = {}
    by_key: dict[tuple, dict] = {}
    for hits in (vector_hits, text_hits):
        for rank, hit in enumerate(hits):
            key = (hit["module_path"], hit["symbol_name"], hit["start_line"])
            effective_rank = rank
            if hit.get("is_declaration_only"):
                effective_rank += _DECLARATION_ONLY_RANK_PENALTY
            if hit.get("is_barrel_file"):
                effective_rank += _BARREL_OR_REEXPORT_RANK_PENALTY
            if _is_auxiliary_path(hit.get("module_path") or ""):
                effective_rank += _AUXILIARY_RANK_PENALTY
            if hit.get("is_member"):
                effective_rank += _MEMBER_RANK_PENALTY
            scores[key] = scores.get(key, 0.0) + 1.0 / (_RRF_K + effective_rank + 1)
            # Merge, don't overwrite: vector_hits carries _distance and
            # text_hits carries _score, never both. A plain `by_key[key] =
            # hit` on a dual-matched chunk left whichever retriever ran
            # second (text_hits) clobbering the first, silently dropping
            # _distance - the field search_index's final "score" is built
            # from - for exactly the chunks both retrievers agree on.
            by_key[key] = {**by_key.get(key, {}), **hit}
    return [by_key[key] for key, _ in sorted(scores.items(), key=lambda item: -item[1])]


def _fts_candidates(
    table, query_text: str, limit: int, language: str | None = None
) -> list[dict]:
    # Degrades to vector-only rather than failing: an index built before
    # full-text existed has no text_idx, and a query full of punctuation can
    # be rejected by the tokenizer. Neither is worth losing search over.
    try:
        query = table.search(query_text, query_type="fts").limit(limit)
        if language:
            # Same pre-filter as the vector side, for the same reason: a
            # minority language's fts hits would otherwise fill most of the
            # over-fetched limit with chunks that get thrown away after
            # fusion, which is exactly the situation the filter exists for.
            query = query.where(f"language = '{_escape_sql_literal(language)}'")
        return query.to_list()
    except Exception:  # noqa: BLE001
        return []


# Language names as they appear in a question, mapped to the identifiers the
# scanner assigns. Detection is deliberately conservative: a wrong pre-filter is
# worse than none, because it removes the correct answer from the candidate pool
# entirely rather than merely ranking it lower.
#
# Two shapes are handled separately. An unambiguous name ("golang", "typescript",
# "c++") can be matched on its own. A name that is also an ordinary English word
# or a prefix of another language ("go", "c", "java" inside "javascript") is only
# accepted next to a cue that makes it a language reference - "the Go library",
# "in C", "the Java implementation".
_UNAMBIGUOUS_QUERY_LANGUAGES = (
    (r"\bgolang\b", "go"),
    (r"\bcpp\b|\bc\+\+(?:\d\d)?(?![\w+])", "cpp"),
    (r"\bcsharp\b|\bc#(?![\w#])|(?<!\w)\.net\b|\b(?:asp|vb|ado)\.net\b", "csharp"),
    (r"\btypescript\b", "typescript"),
    (r"\bjavascript\b", "javascript"),
    (r"\bpython[23]?\b", "python"),
    (r"\bruby\b", "ruby"),
    (r"\brust\b", "rust"),
    (r"\bphp\b", "php"),
)

# "library", "implementation", "side", "code", "binding", "port" - the words that
# turn a bare "Go" or "C" into a language reference rather than a verb or a grade.
_LANGUAGE_CUE = r"(?:library|implementation|impl|module|package|code|side|binding|bindings|port|client|version)"

_CUED_QUERY_LANGUAGES = (
    (rf"\bgo\s+{_LANGUAGE_CUE}\b|\bin\s+go\b", "go"),
    (rf"\bjava\s+{_LANGUAGE_CUE}\b|\bin\s+java\b", "java"),
    # (?![+#]) after the bare-"c" match: \b is satisfied by any non-word
    # character, "+" and "#" included, so \bin\s+c\b alone also matched
    # inside "in C++"/"in C#" - colliding with the already-correct
    # unambiguous cpp/csharp match above and tripping the two-languages
    # decline guard on the exact plain phrasing ("...implemented in C++?")
    # this feature exists to handle.
    (rf"\bc\s+{_LANGUAGE_CUE}\b|\bin\s+c\b(?![+#])", "c"),
)


def _detect_query_language(query_text: str) -> str | None:
    """The language a question explicitly asks about, or None.

    A polyglot repository implements the same concept once per language -
    apache/thrift defines TBinaryProtocol in C++, Java, Python, Ruby, PHP, Go and
    C# - so "where is TBinaryProtocol implemented in the C++ library" has one
    correct answer and seven near-identical wrong ones. Measured on that corpus,
    five of six failures returned a different language's file entirely, because
    the language named in the question was only ever competing as ordinary text.

    Returns None unless exactly one language is named. A question mentioning two
    is not a scoping request, and filtering to either would be a guess.
    """
    lowered = query_text.lower()
    found = set()
    for pattern, language in _UNAMBIGUOUS_QUERY_LANGUAGES:
        if re.search(pattern, lowered):
            found.add(language)
    # "java" would otherwise match inside "javascript", so the cued forms run
    # only after the unambiguous ones have claimed what they can.
    for pattern, language in _CUED_QUERY_LANGUAGES:
        if re.search(pattern, lowered):
            found.add(language)
    if len(found) != 1:
        return None
    return found.pop()


def _table_embedder(table) -> str | None:
    """The embedder identity stamped into this index's rows, or None.

    None both for an index written before the "embedder" column existed and
    for anything that fails to answer this cheaply (a missing column raises
    inside LanceDB itself) - either way the caller falls back to the
    dimension-only check, exactly as before this check existed. Read via a
    single-row select rather than to_arrow() over the whole table: this
    runs on every query, and materializing the full index here would undo
    the in-process speed this path exists for.
    """
    try:
        rows = table.search().select(["embedder"]).limit(1).to_list()
        value = rows[0].get("embedder") if rows else None
        return value if isinstance(value, str) else None
    except Exception:  # noqa: BLE001
        return None


def _shape_results(candidates: list[dict], k: int, *, keyword_only: bool = False) -> list[dict]:
    """Cap chunks per file and project candidates into the public result shape.

    Shared by the normal hybrid path and the keyword-only fallback, so the
    two cannot drift in how they thin a file or which fields they expose.
    The marker is added only on the fallback path, keeping ordinary results
    byte-for-byte what they were before keyword-only indexing existed.
    """
    per_file: dict[str, int] = {}
    raw_results = []
    for candidate in candidates:
        path = candidate["module_path"]
        if per_file.get(path, 0) >= MAX_CHUNKS_PER_FILE:
            continue
        per_file[path] = per_file.get(path, 0) + 1
        raw_results.append(candidate)
        if len(raw_results) == k:
            break
    results = [
        {
            "module_path": result["module_path"],
            "symbol_name": result["symbol_name"],
            "start_line": result["start_line"],
            "end_line": result["end_line"],
            "language": result["language"],
            "imports": result.get("imports") or [],
            "text": result["text"],
            # Full-text hits carry _score, vector hits _distance; neither
            # retriever ran on the keyword-only path but only the former.
            "score": result.get("_score" if keyword_only else "_distance"),
        }
        for result in raw_results
    ]
    if keyword_only:
        for result in results:
            result["keyword_only"] = True
    return results


def search_index(
    repo_path: Path,
    query_text: str,
    k: int = 10,
    language: str | None = None,
    allow_hosted: bool = True,
) -> list[dict]:
    if language is None:
        # The question may name its own language - see _detect_query_language.
        language = _detect_query_language(query_text)
    try:
        table = open_index(repo_path)
    except IndexDimensionMismatchError:
        # An incompatible index must remain actionable; keyword fallback is
        # reserved for unavailable or unreadable indexes.
        raise
    except Exception:  # noqa: BLE001
        # No full table yet (or it is unreadable), but the build may still be
        # embedding - answer from the keyword-only table instead of failing.
        # No query embedding happens on this path, so it needs no provider,
        # token, or consent. If neither table exists, re-raise the original
        # error unchanged: that is still "no index".
        fts_table = _open_fts_table(repo_path)
        if fts_table is None:
            raise
        limit = k * _OVERFETCH_FACTOR
        return _shape_results(
            _rrf_fuse([], _fts_candidates(fts_table, query_text, limit, language)),
            k,
            keyword_only=True,
        )
    # Must use the same hosted-vs-local preference as build_index - see
    # _embed_in_batches. Previously this called embed_texts() directly,
    # which is always local: a hosted-built index searched with a local
    # query vector compared unrelated vector spaces. That was masked by the
    # dimension guard below as long as the two providers' dimensions
    # differed (OpenAI 1536 vs local nomic 768), which turned the mismatch
    # into a loud, actionable error. It stopped being masked the moment the
    # hosted provider became jina-embeddings-v2-base-code, which is also
    # 768-dim: the guard fell silent and every hosted-index search since
    # then returned nonsense ranked against the wrong vector space, with no
    # error at all. Matching the same provider choice at query time removes
    # the coincidence the guard was accidentally relying on.
    query_vectors, query_embedder = _embed_in_batches(
        [query_text], repo_id=_repo_id(repo_path), allow_hosted=allow_hosted, is_query=True
    )
    query_vector = query_vectors[0]

    # The index and the query must come from the same embedding model - see
    # build_index's dimension-drift handling for the mechanism that keeps
    # the index internally consistent. This is the mirror check for the
    # query itself: the available provider can differ between when the
    # index was built and when it's searched (e.g. a hosted token was
    # revoked, added, or rotated between index and search), and a raw
    # dimension mismatch otherwise surfaces as an opaque LanceDB error deep
    # inside table.search() rather than a message telling the user what to
    # do about it. Two different models sharing a dimension (e.g. jina and
    # nomic, both 768) can still slip past this check with unrelated vector
    # spaces - it catches size mismatches, not model mismatches - which is
    # exactly why the query above must choose its provider the same way the
    # index build does, rather than relying on this guard to catch a drift.
    table_dimension = table.schema.field("vector").type.list_size
    if len(query_vector) != table_dimension:
        raise IndexDimensionMismatchError(
            f"the index at {_index_path(repo_path)} holds {table_dimension}-dimension "
            f"vectors but the query embedded to {len(query_vector)} dimensions - the "
            "embedding provider available now differs from the one used to build this "
            f"index. Re-run 'aletheore index {repo_path}' to rebuild it with the "
            "provider currently available"
        )

    # The dimension check above cannot catch two distinct models that
    # happen to produce the same-sized vectors - exactly what let a
    # hosted-jina-built index get silently searched with a local-nomic
    # query vector (both 768-dim) and return coherent-looking but wrong
    # results with no error at all. None on either side means "can't
    # verify" (an index built before this column existed, or a table this
    # check otherwise can't read) and falls through to trusting the
    # dimension check alone, unchanged from before this existed.
    table_embedder = _table_embedder(table)
    if table_embedder is not None and table_embedder != query_embedder:
        raise IndexDimensionMismatchError(
            f"the index at {_index_path(repo_path)} was built with '{table_embedder}' "
            f"embeddings but this query embedded with '{query_embedder}' - both happen "
            f"to produce {table_dimension}-dimension vectors, so without this check the "
            "search would silently rank against an unrelated vector space instead of "
            f"failing loudly. Re-run 'aletheore index {repo_path}' to rebuild it with "
            "the provider currently available"
        )

    # Over-fetch, then thin by file: the chunks displaced by the per-file cap
    # have to be replaced by something, and that something is only available
    # if the search returned more than k to begin with.
    limit = k * _OVERFETCH_FACTOR
    vector_query = table.search(query_vector).limit(limit)
    if language:
        # A pre-filter, not a post-filter - restricting after ranking would
        # return fewer than k results for a language that is a minority of
        # the repo, which is exactly when the filter is worth using. Applied
        # to both retrievers, not just the vector one - see _fts_candidates.
        vector_query = vector_query.where(f"language = '{_escape_sql_literal(language)}'")
    candidates = _rrf_fuse(
        vector_query.to_list(), _fts_candidates(table, query_text, limit, language)
    )
    return _shape_results(candidates, k)
