"""Conservative static HTTP client-to-route candidates.

Recognizable HTTP APIs are joined by method and path. An absolute URL or
partly resolved base yields only an inferred candidate: a path match cannot
prove service identity, runtime execution or successful routing. Query
parameter names are retained while values, fragments and absolute URL origins
are discarded.
"""
from __future__ import annotations

import re
import json
import posixpath
from collections import defaultdict
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote_plus, urljoin, urlsplit

from tree_sitter import Language, Parser
import tree_sitter_c as c
import tree_sitter_cpp as cpp
import tree_sitter_java as java
import tree_sitter_kotlin as kotlin
import tree_sitter_swift as swift
import tree_sitter_c_sharp as csharp
import tree_sitter_php as php
import tree_sitter_ruby as ruby
import tree_sitter_rust as rust
import tree_sitter_go as go
import tree_sitter_javascript as javascript
import tree_sitter_python as python
import tree_sitter_typescript as typescript

from aletheore.python_http_bindings import CONSTRUCTORS, VERBS, binding_scope, direct_http_imports, fallback_constructor
from aletheore.safe_io import read_bytes_or_none, record_unreadable
from aletheore.scanner.detect import _iter_source_files
from aletheore.trace_evidence.routes import matches, parse_template, path_segments

_LANGUAGES = {
    '.py': ('python', Language(python.language())),
    **{ext: ('javascript', Language(javascript.language())) for ext in ('.js', '.jsx', '.mjs', '.cjs')},
    **{ext: ('typescript', Language(typescript.language_typescript())) for ext in ('.ts', '.mts', '.cts', '.vue', '.svelte')},
    '.tsx': ('typescript', Language(typescript.language_tsx())),
    '.go': ('go', Language(go.language())),
    '.rb': ('ruby', Language(ruby.language())),
    '.rs': ('rust', Language(rust.language())),
    '.php': ('php', Language(php.language_php())),
    '.cs': ('csharp', Language(csharp.language())),
    '.java': ('java', Language(java.language())),
    '.kt': ('kotlin', Language(kotlin.language())),
    '.kts': ('kotlin', Language(kotlin.language())),
    '.swift': ('swift', Language(swift.language())),
    '.c': ('c', Language(c.language())),
    **{ext: ('cpp', Language(cpp.language())) for ext in ('.h', '.hpp', '.hh', '.hxx', '.cpp', '.cc', '.cxx')},
}
_METHODS = {'GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS', 'TRACE', 'CONNECT'}
_SYMBOLS = {'function_definition', 'function_declaration', 'method_definition', 'method_declaration', 'method', 'function_item'}
_JS_URL_CONSTANT = re.compile(r'''(?m)^[ \t]*(?:export\s+)?const\s+([A-Z][A-Z0-9_]*)\s*=\s*(['"])([^'"\\\r\n]+)\2\s*;?[ \t]*\r?$''')
_JS_NAMED_IMPORT = re.compile(r'''\bimport\s*\{([^{}]+)\}\s*from\s*(['"])([^'"]+)\2''', re.S)
_PY_URL_CONSTANT = re.compile(r'''(?m)^[ \t]*([A-Z][A-Z0-9_]*)[ \t]*=[ \t]*(['"])([^'"\\\r\n]+)\2[ \t]*(?:#.*)?\r?$''')
_PY_NAMED_IMPORT = re.compile(r'''(?m)^[ \t]*from\s+([.A-Za-z_][.\w]*)\s+import\s+([^\n#]+)''')
_URL_CONSTANT_NAME = r'(?=[A-Z0-9_]*(?:URL|URI|BASE|ENDPOINT|HOST|ORIGIN))[A-Z][A-Z0-9_]*'
_URL_CONSTANT_MODIFIERS = r'(?:(?:export|pub|public|private|protected|static|final|const|let|var|val|local|my|readonly|Dim|Const|constexpr|volatile|inline)\s+)*'
_URL_CONSTANT_TYPE = r'(?:(?:[A-Za-z_]\w*(?:::\w+)*(?:<[^>\n]*>)?[\[\]*&?]*|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s+)'
_URL_CONSTANT_PREFIX = rf'''(?m)^[ \t]*{_URL_CONSTANT_MODIFIERS}{_URL_CONSTANT_TYPE}?({_URL_CONSTANT_NAME})(?:[ \t]*:[ \t]*[^=\n]+)?(?:[ \t]+As[ \t]+[A-Za-z_]\w*)?[ \t]*(?:=|:=|<-)'''
_URL_CONSTANT_LITERAL = re.compile(_URL_CONSTANT_PREFIX + r'''[ \t]*(['"])([^'"\\\r\n]+)\2[ \t]*;?[ \t]*(?:#.*)?\r?$''', re.I)
_URL_CONSTANT_ASSIGN = re.compile(_URL_CONSTANT_PREFIX, re.I)
_ENV_URL_CONFIG = re.compile(r'''(?m)^[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*(?:URL|URI|BASE|ENDPOINT|ORIGIN)[A-Za-z0-9_]*)[ \t]*=[ \t]*(['"]?)([^'"\s#]+)''', re.I)

# The route scanner also recognizes these text-adapted languages. Their HTTP
# clients are intentionally handled with narrow literal-call patterns: no
# source evaluation, URL values, or remote origins are retained.
_TEXT_CLIENT_SUFFIXES = {
    '.pl': 'perl', '.pm': 'perl', '.psgi': 'perl', '.t': 'perl',
    '.cr': 'crystal', '.nim': 'nim', '.jl': 'julia', '.r': 'r',
    '.hs': 'haskell', '.ml': 'ocaml', '.erl': 'erlang',
    '.clj': 'clojure', '.cljc': 'clojure', '.cljs': 'clojure',
    '.lua': 'lua', '.zig': 'zig', '.m': 'objc', '.mm': 'objc',
    '.pas': 'pascal', '.dpr': 'pascal', '.pp': 'pascal', '.lpr': 'pascal',
    '.adb': 'ada', '.ads': 'ada', '.vb': 'vb',
    # Dart is a route-scanned source language without a tree-sitter grammar in
    # this package. Keep client extraction in the same bounded text adapter.
    '.dart': 'dart',
    '.ex': 'elixir', '.exs': 'elixir', '.scala': 'scala',
    '.mli': 'ocaml', '.hrl': 'erlang', '.lhs': 'haskell',
    '.gleam': 'gleam', '.elm': 'elm', '.groovy': 'groovy',
    '.sol': 'solidity',
}
_TEXT_CLIENT_PATTERNS = {
    'perl': [(r'\$\w+\s*->\s*(get|head|post|put|delete)\s*\(\s*[\'\"]([^\'\"]+)', None),
             (r'\b(?:LWP::UserAgent|HTTP::Tiny|Mojo::UserAgent)\s*->\s*new\s*->\s*(get|head|post|put|delete)\s*\(\s*[\'\"]([^\'\"]+)', None)],
    'crystal': [(r'(?:HTTP\s*::\s*Client|client)\s*\.\s*(get|head|post|put|delete)\s*\(\s*[\'\"]([^\'\"]+)', None)],
    'nim': [(r'\w+\s*\.\s*(get|getContent|post|put|delete)\s*\(\s*[\'\"]([^\'\"]+)', None)],
    'julia': [(r'(?:HTTP\s*\.\s*)?(get|head|post|put|delete)\s*\(\s*[\'\"]([^\'\"]+)', None)],
    'r': [(r'(?:httr\s*::\s*)?(GET|HEAD|POST|PUT|DELETE)\s*\(\s*[\'\"]([^\'\"]+)', None)],
    'haskell': [(r'(get|head|post|put|delete)\s*[\( ]\s*[\'\"]([^\'\"]+)', 'GET')],
    'ocaml': [(r'(?:Client|Cohttp_lwt_unix\.Client)\s*\.\s*(get|post|put|delete)\s*\(?\s*(?:Uri\.of_string\s*)?[\'\"]([^\'\"]+)', None)],
    'erlang': [(r'httpc\s*:\s*request\s*\(\s*(get|post|put|delete)\s*,\s*\{\s*[\'\"]([^\'\"]+)', None)],
    'clojure': [(r'(?:clj-http\.client|aleph\.http|hato\.client|babashka\.http-client|client|http)\s*/\s*(get|head|post|put|delete)\s+[\'\"]([^\'\"]+)', None)],
    'lua': [(r'(?:http|client)\s*\.\s*request\s*\(\s*[\'\"]([^\'\"]+)', 'GET')],
    'zig': [(r'\.fetch\s*\(\s*\.\s*\{[^}]*?\.location\s*=\s*[\'\"]([^\'\"]+)', 'GET')],
    'objc': [(r'\bURL(?:WithString|WithStringLiteral)\s*:\s*@?[\'\"]([^\'\"]+)', 'GET')],
    'pascal': [(r'\b(?:HTTP|Client|IdHTTP\w*)\s*\.\s*(Get|Head|Post|Put|Delete)\s*\(\s*[\'\"]([^\'\"]+)', None)],
    'ada': [(r'\bAWS\s*\.\s*Client\s*\.\s*(Get|Head|Post|Put|Delete)\s*\(\s*[\'\"]([^\'\"]+)', None)],
    'vb': [(r'\b(?:client|[A-Za-z_]\w*(?:HttpClient|Client))\s*\.\s*(Get(?:Async|StringAsync|ByteArrayAsync|StreamAsync|FromJsonAsync)|Post(?:Async|AsJsonAsync|AsXmlAsync)|Put(?:Async|AsJsonAsync|AsXmlAsync)|Patch(?:Async|AsJsonAsync)|DeleteAsync)(?:\s*\(\s*Of\s+[^)]*\))?\s*\(\s*[\'\"]([^\'\"]+)', None)],
    'prolog': [(r'\bhttp_(get|post)\s*\(\s*[\'\"]([^\'\"]+)', None),
                (r'\bhttp_open\s*\(\s*[\'\"]([^\'\"]+)', 'GET')],
}


def _text_http_calls(source: bytes, rel: str, language: str, constants=None) -> list[dict]:
    """Extract literal calls and unambiguous single-assignment URL aliases."""
    text = source.decode('utf-8', 'replace')
    if language == 'objc' and not re.search(
            r'\b(?:dataTaskWithURL|dataTaskWithRequest|uploadTaskWithRequest|downloadTaskWithURL|AFNetworking|AFHTTPSessionManager|AFHTTPRequestOperationManager)\b', text):
        return []
    calls = []
    request_url_ranges = []
    if language == 'dart':
        # Bind only the common Dart HTTP APIs from their imports and local
        # constructors. This avoids treating arbitrary `.get()` methods as
        # network calls while covering package:http, Dio, and dart:io.
        http_aliases = set()
        for imported in re.finditer(
                r'''(?m)^\s*import\s+['"]package:http/http\.dart['"](?:\s+as\s+(\w+))?''', text):
            http_aliases.add(imported.group(1) or 'http')
        dio_aliases = set()
        dio_initial_bases = {}
        if re.search(r'''(?m)^\s*import\s+['"]package:dio/dio\.dart['"]''', text):
            for match in re.finditer(
                    r'''(?m)^\s*(?:final|var|late\s+final)\s+(\w+)\s*=\s*Dio\s*\(([^\n;]*)''', text):
                receiver, initializer = match.groups()
                dio_aliases.add(receiver)
                options = re.search(r'''\bBaseOptions\s*\((?:(?!\)\s*\)).)*?\bbaseUrl\s*:\s*([^,\n)]+)''', initializer)
                if options:
                    expression = options.group(1).strip()
                    dio_initial_bases[receiver] = _text_configured_url_expression(expression, text, constants)
        io_clients = set()
        if re.search(r'''(?m)^\s*import\s+['"]dart:io['"]''', text):
            io_clients = {match.group(1) for match in re.finditer(
                r'''(?m)^\s*(?:final|var|late\s+final)\s+(\w+)\s*=\s*HttpClient\s*\(''', text)}

        def dart_url(argument, needs_uri=False):
            if needs_uri:
                parsed = re.fullmatch(r'''\s*Uri\s*\.\s*parse\s*\((.*)\)\s*''', argument, re.S)
                if not parsed:
                    return None
                argument = parsed.group(1).strip()
            literal = re.fullmatch(r'''(['"])(.*?)\1''', argument, re.S)
            if literal:
                return re.sub(r'\$\{?([A-Za-z_]\w*)\}?', '{param}', literal.group(2))
            if re.fullmatch(r'[A-Za-z_]\w*', argument):
                return (constants or {}).get(argument) or _text_environment_alias(argument, text, constants)
            return _text_dynamic_url_template_expression(argument, text, constants, 'dart')

        dart_calls = []
        verb_methods = {'get': 'GET', 'post': 'POST', 'put': 'PUT', 'patch': 'PATCH',
                        'delete': 'DELETE', 'head': 'HEAD'}
        receiver_calls = re.compile(
            r'\b([A-Za-z_]\w*)\s*\.\s*(get|post|put|patch|delete|head)\s*\(')
        for match in receiver_calls.finditer(text):
            receiver, verb = match.groups()
            use_uri = receiver in http_aliases
            if receiver not in dio_aliases and not use_uri:
                continue
            argument = _text_call_argument(text, match.end())
            raw = dart_url(argument, needs_uri=use_uri) if argument else None
            dart_calls.append((match, verb_methods[verb], raw,
                               'Dart ' + ('package:http' if use_uri else 'Dio'), receiver))
        for receiver in io_clients:
            for match in re.finditer(rf'\b{re.escape(receiver)}\s*\.\s*(getUrl|openUrl)\s*\(', text):
                if match.group(1) == 'getUrl':
                    method, url_expr = 'GET', _text_call_argument(text, match.end())
                else:
                    open_url = re.match(r'''\s*(['"])([A-Za-z]+)\1\s*,\s*''', text[match.end():])
                    method = open_url.group(2).upper() if open_url else None
                    url_expr = (_text_call_argument(text, match.end() + open_url.end())
                                if open_url else '')
                raw = dart_url(url_expr, needs_uri=True)
                dart_calls.append((match, method, raw, 'Dart dart:io HttpClient', receiver))
        for match, method, raw, client, receiver in dart_calls:
            line = text.count('\n', 0, match.start()) + 1
            column = match.start() - text.rfind('\n', 0, match.start())
            if method not in _METHODS:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': 'dynamic or unsupported method'})
                continue
            if raw is None:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': 'dynamic or unsupported URL'})
                continue
            if client == 'Dart Dio' and receiver in dio_initial_bases:
                base = dio_initial_bases[receiver]
                assignments = list(re.finditer(
                    rf'''\b{re.escape(receiver)}\s*\.\s*options\s*\.\s*baseUrl\s*=\s*([^;\n]+)''', text))
                assignments = [item for item in assignments if item.start() < match.start()]
                if assignments:
                    base = _text_configured_url_expression(assignments[-1].group(1).strip(), text, constants)
                if base is None:
                    calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                                  'reason': 'dynamic or unsupported URL'})
                    continue
                if not re.match(r'^https?://', raw, re.I):
                    raw = base + raw
            location = _normalise_url(raw, True)
            if 'reason' in location:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': location['reason']})
                continue
            calls.append({'method': method, 'path': location['path'], 'client': client,
                          'file': rel, 'line': line, 'column': column, 'symbol': None,
                          'evidence_type': 'static', 'source': 'text-client-adapter',
                          'confidence': 'inferred',
                          'note': 'Dart HTTP client and request path are statically inferred; runtime dispatch is not verified'})
    if language == 'elixir':
        known_clients = {'Req', 'HTTPoison', 'Tesla'}
        client_aliases = {name: name for name in known_clients}
        for alias_match in re.finditer(
                r'(?m)^\s*alias\s+(Req|HTTPoison|Tesla)(?:\s*,\s*as:\s*([A-Z]\w*))?', text):
            original, alias = alias_match.groups()
            client_aliases[alias or original] = original

        elixir_calls = []
        methods = {'get': 'GET', 'post': 'POST', 'put': 'PUT', 'patch': 'PATCH',
                   'delete': 'DELETE', 'head': 'HEAD', 'options': 'OPTIONS'}
        for receiver in client_aliases:
            for match in re.finditer(
                    rf'\b{re.escape(receiver)}\s*\.\s*(get|post|put|patch|delete|head|options)\s*!?\s*\(', text):
                argument = _text_call_argument(text, match.end())
                raw = None
                literal = re.fullmatch(r'''(['"])(.*?)\1''', argument or '', re.S)
                if literal:
                    raw = re.sub(r'#\{[^{}]*\}', '{param}', literal.group(2))
                elif argument:
                    raw = ((constants or {}).get(argument.strip())
                           or _text_environment_alias(argument.strip(), text, constants)
                           or _text_dynamic_url_template_expression(argument, text, constants, 'elixir'))
                elixir_calls.append((match, methods[match.group(1)], raw, client_aliases[receiver]))

            request = re.compile(
                rf'\b{re.escape(receiver)}\s*\.\s*request!?\s*\(\s*method:\s*:([a-z]+)\s*,\s*url:\s*'
                r'''(['"])(.*?)\2''', re.S)
            for match in request.finditer(text):
                method = methods.get(match.group(1))
                raw = re.sub(r'#\{[^{}]*\}', '{param}', match.group(3))
                elixir_calls.append((match, method, raw, client_aliases[receiver]))

        for match, method, raw, library in elixir_calls:
            line = text.count('\n', 0, match.start()) + 1
            column = match.start() - text.rfind('\n', 0, match.start())
            if method not in _METHODS:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': 'dynamic or unsupported method'})
                continue
            if raw is None:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': 'dynamic or unsupported URL'})
                continue
            location = _normalise_url(raw, True)
            if 'reason' in location:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': location['reason']})
                continue
            calls.append({'method': method, 'path': location['path'],
                          'client': f'Elixir {library}', 'file': rel,
                          'line': line, 'column': column, 'symbol': None,
                          'evidence_type': 'static', 'source': 'text-client-adapter',
                          'confidence': 'inferred',
                          'note': 'recognized Elixir HTTP client call with a static path; runtime dispatch is not verified'})
    if language == 'scala':
        scalaj_names = set()
        for imported in re.finditer(r'(?m)^\s*import\s+scalaj\.http\.(?:Http|_)(?:\s*=>\s*(\w+))?', text):
            scalaj_names.add(imported.group(1) or 'Http')
        sttp_names = set()
        for imported in re.finditer(r'(?m)^\s*import\s+sttp\.client3\.(?:\{([^}]+)\}|([A-Za-z_*][\w*]*))', text):
            symbols = (imported.group(1) or imported.group(2) or '').split(',')
            for symbol in symbols:
                binding = re.fullmatch(r'\s*(basicRequest|quickRequest)(?:\s*=>\s*(\w+))?\s*', symbol)
                if binding:
                    sttp_names.add(binding.group(2) or binding.group(1))
                elif symbol.strip() == '_':
                    sttp_names.update({'basicRequest', 'quickRequest'})

        scala_calls = []
        scala_methods = {'get': 'GET', 'post': 'POST', 'put': 'PUT', 'patch': 'PATCH',
                         'delete': 'DELETE', 'head': 'HEAD', 'options': 'OPTIONS'}
        for name in scalaj_names:
            pattern = re.compile(
                rf'\b{re.escape(name)}\s*\(\s*(?:"([^"]*)"|\'([^\']*)\'|([A-Za-z_]\w*))\s*\)([^;\n]*)'
                r'\.(?:asString|asBytes|asToken|asParams|asXml|execute)\b')
            for match in pattern.finditer(text):
                raw = next((group for group in match.groups()[:3] if group is not None), None)
                if raw and re.fullmatch(r'[A-Za-z_]\w*', raw):
                    raw = ((constants or {}).get(raw)
                           or _text_environment_alias(raw, text, constants))
                tail = match.group(4)
                explicit = re.search(r'\.method\s*\(\s*"([A-Za-z]+)"\s*\)', tail)
                method = explicit.group(1).upper() if explicit else (
                    'POST' if re.search(r'\.(?:postForm|postData|postMulti)\s*\(', tail) else 'GET')
                if raw is not None:
                    raw = re.sub(r'\$\{?([A-Za-z_]\w*)\}?', '{param}', raw)
                scala_calls.append((match, method, raw, 'scalaj-http'))

        for name in sttp_names:
            pattern = re.compile(
                rf'\b{re.escape(name)}\s*\.\s*(get|post|put|patch|delete|head|options)\s*\(\s*uri"([^"]*)"'
                r'[^;\n]*?\.send\s*\(', re.S)
            for match in pattern.finditer(text):
                raw = re.sub(r'\$\{?([A-Za-z_]\w*)\}?', '{param}', match.group(2))
                scala_calls.append((match, scala_methods[match.group(1)], raw, 'sttp'))

        if re.search(r'(?m)^\s*import\s+play\.api\.libs\.ws\.', text):
            play_receivers = set(re.findall(
                r'\b(?:val|var)\s+([A-Za-z_]\w*)\s*:\s*(?:play\.api\.libs\.ws\.)?WSClient\b', text))
            pattern = re.compile(
                r'\b\w+\s*\.\s*url\s*\(\s*(?:"([^"]*)"|\'([^\']*)\'|([A-Za-z_]\w*))\s*\)'
                r'(?:\s*\.\s*\w+\s*\([^()\n]*\))*\s*\.\s*(get|post|put|patch|delete|head|options)\s*\(',
                re.I)
            for match in pattern.finditer(text):
                receiver = re.match(r'\b([A-Za-z_]\w*)\s*\.\s*url\b', text[match.start():])
                if not receiver or receiver.group(1) not in play_receivers:
                    continue
                raw = next((group for group in match.groups()[:3] if group is not None), None)
                if raw and re.fullmatch(r'[A-Za-z_]\w*', raw):
                    raw = ((constants or {}).get(raw)
                           or _text_environment_alias(raw, text, constants))
                if raw is not None:
                    raw = re.sub(r'\$\{?([A-Za-z_]\w*)\}?', '{param}', raw)
                scala_calls.append((match, scala_methods[match.group(4).lower()], raw, 'Play WS'))

        if re.search(r'(?m)^\s*import\s+akka\.http\.scaladsl\.model(?:\.|\s*\{)', text):
            pattern = re.compile(r'\bHttpRequest\s*\(([^()\n]{1,2000})\)')
            for match in pattern.finditer(text):
                context = text[max(0, match.start() - 160):match.start()]
                if not re.search(r'\bsingleRequest\s*\(\s*$', context):
                    continue
                arguments = match.group(1)
                uri = re.search(r'\buri\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', arguments)
                if not uri:
                    continue
                raw = uri.group(1) if uri.group(1) is not None else uri.group(2)
                method = re.search(r'\bmethod\s*=\s*(?:HttpMethods\s*\.\s*)?(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b', arguments, re.I)
                verb = method.group(1).upper() if method else 'GET'
                raw = re.sub(r'\$\{?([A-Za-z_]\w*)\}?', '{param}', raw)
                scala_calls.append((match, verb, raw, 'Akka HTTP'))

        for match, method, raw, library in scala_calls:
            line = text.count('\n', 0, match.start()) + 1
            column = match.start() - text.rfind('\n', 0, match.start())
            if raw is None:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': 'dynamic or unsupported URL'})
                continue
            location = _normalise_url(raw, True)
            if 'reason' in location:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': location['reason']})
                continue
            calls.append({'method': method, 'path': location['path'],
                          'client': f'Scala {library}', 'file': rel,
                          'line': line, 'column': column, 'symbol': None,
                          'evidence_type': 'static', 'source': 'text-client-adapter',
                          'confidence': 'inferred',
                          'note': 'recognized Scala HTTP request and static URI; runtime execution is not verified'})
    if language == 'haskell':
        # parseRequest builds a Request value; only an http-client execution
        # function sends it. Bind the two before reporting an outbound call.
        imports = list(re.finditer(
            r'(?m)^\s*import\s+(qualified\s+)?Network\.HTTP\.(?:Client|Simple|Conduit)\b(?:\s+as\s+(\w+))?',
            text))
        qualifiers = {match.group(2) for match in imports if match.group(2)}
        if any(not match.group(1) for match in imports):
            qualifiers.add(None)
        request_bindings = {}
        for qualifier in qualifiers:
            prefix = (rf'{re.escape(qualifier)}\s*\.\s*' if qualifier else '')
            binding = re.compile(
                rf'(?m)^\s*(?:let\s+)?([A-Za-z_]\w*)\s*(?:<-|=)\s*{prefix}parseRequest\s+'
                r'(?:(?:"([^"]*)"|\'([^\']*)\')|([A-Za-z_]\w*))')
            for match in binding.finditer(text):
                raw = match.group(2) if match.group(2) is not None else match.group(3)
                if raw is None:
                    raw = match.group(4)
                request_bindings.setdefault(match.group(1), []).append((match, raw))

        executor_names = r'(?:httpLBS|httpLbs|httpBS|httpJSON|httpJSONEither|httpNoBody|httpSink|httpSource|withResponse|responseOpen)'
        for qualifier in qualifiers:
            prefix = (rf'{re.escape(qualifier)}\s*\.\s*' if qualifier else '')
            execution = re.compile(rf'\b{prefix}{executor_names}\s+(?:\(\s*)?([A-Za-z_]\w*)\b')
            for match in execution.finditer(text):
                bindings = request_bindings.get(match.group(1), [])
                if len(bindings) != 1:
                    continue
                _, raw = bindings[0]
                method = 'GET'
                verb = re.match(r'^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+', raw or '')
                if verb:
                    method, raw = verb.group(1), raw[verb.end():]
                if raw and re.fullmatch(r'[A-Za-z_]\w*', raw):
                    raw = ((constants or {}).get(raw)
                           or _text_environment_alias(raw, text, constants)
                           or _text_dynamic_url_alias(raw, text, constants, language))
                elif raw is not None:
                    raw = _text_dynamic_url_template_expression(
                        raw, text, constants, language, literal_content=True)
                line = text.count('\n', 0, match.start()) + 1
                column = match.start() - text.rfind('\n', 0, match.start())
                if raw is None:
                    calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                                  'reason': 'dynamic or unsupported URL'})
                    continue
                location = _normalise_url(raw, True)
                if 'reason' in location:
                    calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                                  'reason': location['reason']})
                    continue
                calls.append({'method': method, 'path': location['path'],
                              'client': 'Haskell http-client', 'file': rel,
                              'line': line, 'column': column, 'symbol': None,
                              'evidence_type': 'static', 'source': 'text-client-adapter',
                              'confidence': 'inferred',
                              'note': 'Haskell request construction is linked to an http-client execution call'})
            inline = re.compile(
                rf'\b{prefix}(?:httpLBS|httpLbs|httpBS|httpJSON|httpJSONEither|httpNoBody|httpSink|httpSource)\s*=<<\s*{prefix}parseRequest\s+'
                r'(?:(?:"([^"]*)"|\'([^\']*)\'))')
            for match in inline.finditer(text):
                raw = match.group(1) if match.group(1) is not None else match.group(2)
                method = 'GET'
                verb = re.match(r'^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+', raw)
                if verb:
                    method, raw = verb.group(1), raw[verb.end():]
                raw = _text_dynamic_url_template_expression(
                    raw, text, constants, language, literal_content=True)
                line = text.count('\n', 0, match.start()) + 1
                column = match.start() - text.rfind('\n', 0, match.start())
                if raw is None:
                    calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                                  'reason': 'dynamic or unsupported URL'})
                    continue
                location = _normalise_url(raw, True)
                if 'reason' in location:
                    calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                                  'reason': location['reason']})
                    continue
                calls.append({'method': method, 'path': location['path'],
                              'client': 'Haskell http-client', 'file': rel,
                              'line': line, 'column': column, 'symbol': None,
                              'evidence_type': 'static', 'source': 'text-client-adapter',
                              'confidence': 'inferred',
                              'note': 'Haskell request is executed inline through http-client'})
    embedded_call_rules = {
        'perl': ((r'\$\w+\s*->\s*(get|head|post|put|delete)\s*\(', None),),
        'r': ((r'(?:httr\s*::\s*)?(GET|HEAD|POST|PUT|DELETE)\s*\(', None),),
        'lua': ((r'(?:http|client)\s*\.\s*request\s*\(', 'GET'),),
        'clojure': (
            (r'\(\s*(?:clj-http\.client|aleph\.http|hato\.client|babashka\.http-client|client|http)\s*/'
             r'\s*(get|head|post|put|delete)\s+', None),
        ),
    }
    for prefix_pattern, fixed_method in embedded_call_rules.get(language, ()):
        for call_match in re.finditer(prefix_pattern, text, re.I):
            argument_start = call_match.end()
            argument = _text_call_argument(text, argument_start)
            configured_expression = re.search(
                r'(?:getenv|environ|ENV\s*\[|\$ENV\s*\{|ProcessInfo|System/getenv|process\.env|'
                r'paste0\s*\(|\bstr\s*\(|[+&^]|\.\.)', argument, re.I)
            if not argument or configured_expression is None:
                continue
            method = fixed_method or call_match.group(1).upper()
            line = text.count('\n', 0, call_match.start()) + 1
            column = call_match.start() - text.rfind('\n', 0, call_match.start())
            raw_url = _text_configured_url_expression(argument, text, constants)
            if raw_url is None:
                raw_url = _text_dynamic_url_template_expression(argument, text, constants, language)
            if raw_url is None:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': 'dynamic or unsupported URL'})
                continue
            location = _normalise_url(raw_url, True)
            if 'reason' in location:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': location['reason']})
                continue
            calls.append({'method': method, 'path': location['path'], 'client': f'{language} HTTP client',
                          'file': rel, 'line': line, 'column': column, 'symbol': None,
                          'evidence_type': 'static', 'source': 'text-client-adapter', 'confidence': 'inferred',
                          'note': 'configured URL expression is statically composed from a checked-in example and literals; runtime configuration is not verified'})
    if language == 'lua':
        modules = {match.group(1) for match in re.finditer(
            r'''(?m)^\s*(?:local\s+)?([A-Za-z_]\w*)\s*=\s*require\s*\(?\s*['"]resty\.http['"]\s*\)?''', text)}
        clients = {match.group(1) for module in modules for match in re.finditer(
            rf'''(?m)^\s*(?:local\s+)?([A-Za-z_]\w*)\s*=\s*{re.escape(module)}\.new\s*\(\s*\)''', text)}
        request_uri = re.compile(
            r'''\b([A-Za-z_]\w*)\s*:\s*request_uri\s*\(\s*(?:['"]([^'"]+)['"]|([A-Za-z_]\w*))\s*(?:,\s*\{([^}]*)\})?''')
        for match in request_uri.finditer(text):
            if match.group(1) not in clients:
                continue
            raw_url = match.group(2)
            if raw_url is None and match.group(3) is not None:
                raw_url = ((constants or {}).get(match.group(3))
                           or _text_environment_alias(match.group(3), text, constants))
            options = match.group(4) or ''
            configured_method = re.search(r'''\bmethod\s*=\s*['"]([^'"]+)['"]''', options)
            method = configured_method.group(1).upper() if configured_method else 'GET'
            line = text.count('\n', 0, match.start()) + 1
            column = match.start() - text.rfind('\n', 0, match.start())
            if method not in _METHODS:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': 'dynamic or unsupported method'})
                continue
            if raw_url is None:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': 'dynamic or unsupported URL'})
                continue
            location = _normalise_url(raw_url, True)
            if 'reason' in location:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': location['reason']})
                continue
            calls.append({'method': method, 'path': location['path'], 'client': 'Lua resty.http',
                          'file': rel, 'line': line, 'column': column, 'symbol': None,
                          'evidence_type': 'static', 'source': 'text-client-adapter', 'confidence': 'inferred',
                          'note': 'resty.http request URI and optional method are statically inferred; runtime dispatch is not verified'})
    if language == 'r' and re.search(r'(?m)^\s*(?:library|require)\s*\(\s*httr2\s*\)|\bhttr2::', text):
        request_pattern = re.compile(r"\b(?:httr2::)?request\s*\(\s*(?:url\s*=\s*)?(?:(['\"])(.*?)\1|([^,\)\s]+))")
        for request in request_pattern.finditer(text):
            tail_lines = text[request.end():request.end() + 1200].splitlines(keepends=True)
            chain_lines = []
            for line_part in tail_lines[:16]:
                if not line_part.strip():
                    break
                chain_lines.append(line_part)
                stripped = line_part.rstrip()
                if not stripped.endswith(('|>', '%>%')) and not line_part.lstrip().startswith(('|>', '%>%')):
                    break
            tail = ''.join(chain_lines)
            performed = re.search(r'\breq_perform\s*\(', tail)
            if performed is None:
                continue
            chain = tail[:performed.start()]
            method_match = re.search(r"\breq_method\s*\(\s*(['\"])(.*?)\1\s*\)", chain)
            method = method_match.group(2).upper() if method_match else 'GET'
            line = text.count('\n', 0, request.start()) + 1
            column = request.start() - text.rfind('\n', 0, request.start())
            raw_url = request.group(2)
            if raw_url is None and request.group(3) is not None:
                raw_url = ((constants or {}).get(request.group(3))
                           or _text_environment_alias(request.group(3), text, constants))
            if method not in _METHODS:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': 'dynamic or unsupported method'})
                continue
            if raw_url is None:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': 'dynamic or unsupported URL'})
                continue
            location = _normalise_url(raw_url, True)
            if 'reason' in location:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': location['reason']})
                continue
            calls.append({'method': method, 'path': location['path'], 'client': 'R httr2',
                          'file': rel, 'line': line, 'column': column, 'symbol': None,
                          'evidence_type': 'static', 'source': 'text-client-adapter', 'confidence': 'inferred',
                          'note': 'httr2 request URL and optional method are statically inferred; execution and runtime dispatch are not verified'})
    if language == 'objc' and re.search(r'\bdataTaskWithRequest\s*:', text):
        url_values = {}
        url_declarations = {}
        for match in re.finditer(
                r'\bNSURL\s*\*\s*([A-Za-z_]\w*)\s*=\s*\[\s*NSURL\s+URLWithString\s*:\s*@?(["\'])(.*?)\2\s*\]',
                text, re.S):
            url_values.setdefault(match.group(1), []).append(match.group(3))
            url_declarations.setdefault(match.group(1), []).append((match.start(), match.end()))
        request_values = {}
        request_url_variables = set()
        request_pattern = re.compile(
            r'(?:(?:NSMutableURLRequest|NSURLRequest)\s*\*\s*)?([A-Za-z_]\w*)\s*=\s*'
            r'\[\s*(?:NSMutableURLRequest|NSURLRequest)\s+requestWithURL\s*:\s*'
            r'(?:\[\s*NSURL\s+URLWithString\s*:\s*@?(["\'])(.*?)\2\s*\]|([A-Za-z_]\w*))\s*\]')
        for match in request_pattern.finditer(text, re.S):
            request_url_ranges.append((match.start(), match.end()))
            if match.group(4):
                request_url_variables.add(match.group(4))
            raw = match.group(3) if match.group(3) is not None else (
                url_values.get(match.group(4), [None])[0] if len(url_values.get(match.group(4), [])) == 1 else None)
            request_values.setdefault(match.group(1), []).append(raw)
        for variable in request_url_variables:
            request_url_ranges.extend(url_declarations.get(variable, ()))
        request_methods = {}
        for match in re.finditer(
                r'\[\s*([A-Za-z_]\w*)\s+setHTTPMethod\s*:\s*([^\]]+)\]|'
                r'\b([A-Za-z_]\w*)\.HTTPMethod\s*=\s*([^;\n]+)', text, re.S):
            request = match.group(1) or match.group(3)
            expression = match.group(2) or match.group(4)
            literal = re.fullmatch(r'\s*@?(["\'])(.*?)\1\s*', expression, re.S)
            request_methods.setdefault(request, []).append(literal.group(2).upper() if literal else None)
        for task in re.finditer(r'\bdataTaskWithRequest\s*:\s*([A-Za-z_]\w*)', text):
            request = task.group(1)
            urls = request_values.get(request, [])
            methods = request_methods.get(request, [])
            reason = None
            if len(urls) != 1 or urls[0] is None:
                reason = 'dynamic or unsupported URL'
            elif len(methods) > 1 or any(method not in _METHODS for method in methods):
                reason = 'dynamic or unsupported method'
            if reason:
                calls.append({'file': rel, 'line': text.count('\n', 0, task.start()) + 1,
                              'column': task.start() - text.rfind('\n', 0, task.start()),
                              'symbol': None, 'reason': reason})
                continue
            location = _normalise_url(urls[0], True)
            if 'reason' in location:
                calls.append({'file': rel, 'line': text.count('\n', 0, task.start()) + 1,
                              'column': task.start() - text.rfind('\n', 0, task.start()),
                              'symbol': None, 'reason': location['reason']})
                continue
            calls.append({'method': methods[0] if methods else 'GET', 'path': location['path'],
                          'client': 'objc URLSession', 'file': rel,
                          'line': text.count('\n', 0, task.start()) + 1,
                          'column': task.start() - text.rfind('\n', 0, task.start()), 'symbol': None,
                          'evidence_type': 'static', 'source': 'text-client-adapter', 'confidence': 'inferred',
                          'note': 'URLRequest URL and optional HTTP method are statically inferred; receiver and runtime dispatch are not verified'})
    if language == 'objc' and re.search(r'\b(?:AFNetworking|AFHTTPSessionManager|AFHTTPRequestOperationManager)\b', text):
        af_call = re.compile(r"\[\s*(?:\[[^\]\n]*\]|[A-Za-z_$][\w$]*)\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s*:\s*(?:@?(['\"])(.*?)\2|([A-Za-z_$][\w$]*))", re.S)
        for match in af_call.finditer(text):
            method = match.group(1).upper()
            raw_url = match.group(3)
            if raw_url is None and match.group(4) is not None:
                raw_url = _text_environment_alias(match.group(4), text, constants)
                if raw_url is None:
                    raw_url = _text_dynamic_url_alias(match.group(4), text, constants, language)
            line = text.count('\n', 0, match.start()) + 1
            column = match.start() - text.rfind('\n', 0, match.start())
            if raw_url is None:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': 'dynamic or unsupported URL'})
                continue
            location = _normalise_url(raw_url, True)
            if 'reason' in location:
                calls.append({'file': rel, 'line': line, 'column': column, 'symbol': None,
                              'reason': location['reason']})
                continue
            calls.append({'method': method, 'path': location['path'],
                          'client': 'objc AFNetworking', 'file': rel,
                          'line': line, 'column': column, 'symbol': None,
                          'evidence_type': 'static', 'source': 'text-client-adapter', 'confidence': 'inferred',
                          'note': 'AFNetworking method and URL are statically inferred; receiver and runtime dispatch are not verified'})
    haskell_string_spans = ([match.span() for match in re.finditer(
        r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", text)]
        if language == 'haskell' else [])

    def inside_haskell_string(offset):
        return any(start <= offset < end for start, end in haskell_string_spans)

    for pattern, fixed_method in _TEXT_CLIENT_PATTERNS.get(language, ()):
        expression = pattern.replace(r"[\'\"]([^\'\"]+)", r"(?:[\'\"]([^\'\"]+)[\'\"]|\$?([A-Za-z_]\w*))")
        for match in re.finditer(expression, text, re.I):
            if language == 'haskell' and inside_haskell_string(match.start()):
                continue
            if language == 'objc' and any(start <= match.start() < end for start, end in request_url_ranges):
                continue
            if fixed_method:
                if language == 'haskell' and 'parseRequest' not in pattern:
                    method, raw_path = match.group(1).upper(), match.group(2) or match.group(3)
                else:
                    method = fixed_method
                    raw_path = match.group(1) or match.group(2)
            elif language in {'pascal', 'ada'}:
                method, raw_path = match.group(1).upper(), match.group(2) or match.group(3)
            elif language == 'vb':
                verb = re.match(r'^(GET|POST|PUT|PATCH|DELETE)', match.group(1), re.I)
                method = verb.group(1).upper() if verb else None
                raw_path = match.group(2) or match.group(3)
            elif language == 'haskell':
                if 'parseRequest' in pattern:
                    method, raw_path = 'GET', match.group(1) or match.group(2)
                else:
                    method, raw_path = match.group(1).upper(), match.group(2) or match.group(3)
            elif language == 'lua':
                method, raw_path = 'GET', match.group(1) or match.group(2)
            elif language == 'zig':
                method, raw_path = 'GET', match.group(1) or match.group(2)
            elif language == 'objc':
                method, raw_path = 'GET', match.group(1) or match.group(2)
            else:
                method, raw_path = match.group(1).upper(), match.group(2) or match.group(3)
                if language == 'nim' and method == 'GETCONTENT':
                    method = 'GET'
            prefix_pattern = pattern.split(r"[\'\"]", 1)[0]
            prefix_match = re.match(prefix_pattern, text[match.start():], re.I)
            argument = (_text_call_argument(text, match.start() + prefix_match.end())
                        if prefix_match else None)
            simple_argument = (argument is not None and (
                re.fullmatch(r'''@?(['\"])[^'\"\\\r\n]*\1''', argument, re.S)
                or re.fullmatch(r'\$?[A-Za-z_]\w*', argument)))
            literal_argument = (argument is not None and re.fullmatch(
                r'''@?(['\"])[^'\"\\\r\n]*\1''', argument, re.S))
            if literal_argument:
                template_path = _text_dynamic_url_template_expression(argument, text, constants, language)
                if template_path is not None:
                    raw_path = template_path
            elif argument is not None and not simple_argument:
                dynamic_path = _text_dynamic_url_template_expression(argument, text, constants, language)
                if dynamic_path is None:
                    calls.append({'file': rel, 'line': text.count('\n', 0, match.start()) + 1,
                                  'column': match.start() - text.rfind('\n', 0, match.start()),
                                  'symbol': None, 'reason': 'dynamic or unsupported URL'})
                    continue
                raw_path = dynamic_path
            if raw_path and re.fullmatch(r'\$?[A-Za-z_]\w*', raw_path):
                name = re.escape(raw_path.lstrip('$'))
                if language == 'clojure':
                    declaration = rf'''(?im)^[ \t]*\(\s*def\s+{name}'''
                    assignments = list(re.finditer(declaration, text))
                    literal = re.compile(declaration + r'''\s+(['\"])([^'\"\r\n]+)\1\s*\)[ \t]*\r?$''')
                else:
                    declaration = (
                    rf'''(?im)^[ \t]*\(*\s*(?:(?:const|let|var|my|local|final|readonly|static|Dim|def)\s+)?'''
                    rf'''(?:[A-Za-z_]\w*(?:\s*<[^>\n]+>)?(?:\[\])?(?:\s*[*&])?\s*)?\$?{name}'''
                    rf'''(?:\s+(?:As\s+)?[A-Za-z_]\w*)?(?:\s*:\s*(?:constant\s+)?[A-Za-z_]\w*)?'''
                    )
                    assignments = list(re.finditer(declaration + r'''\s*(?:<-|:=|=(?!=))''', text))
                    literal = re.compile(declaration + r'''\s*(?:<-|:=|=(?!=))\s*@?(['\"])([^'\"\r\n]+)\1\s*[;,]?\s*\)*[ \t]*(?:#.*)?\r?$''')
                values = [item for item in literal.finditer(text) if item.start() < match.start()]
                if not assignments:
                    raw_path = ((constants or {}).get(raw_path)
                                or _text_environment_alias(raw_path, text, constants))
                    if raw_path is None and language == 'prolog':
                        concat = re.search(
                            rf'''\bstring_concat\s*\(\s*(['"])([^'"\\\r\n]+)\1\s*,\s*([A-Za-z_]\w*)\s*,\s*{name}\s*\)''',
                            text, re.I)
                        if concat:
                            raw_path = concat.group(2) + '{param}'
                    if raw_path is None:
                        raw_path = None
                elif len(assignments) == 1 and len(values) == 1:
                    raw_path = values[0].group(2)
                    raw_path = _text_dynamic_url_template_expression(
                        raw_path, text, constants, language, literal_content=True,
                        quote=values[0].group(1))
                elif len(assignments) == 1:
                    assigned_expression = _text_assignment_expression(text, assignments[0].end())
                    raw_path = _text_configured_url_expression(assigned_expression, text, constants)
                    if raw_path is None:
                        raw_path = _text_dynamic_url_template_expression(
                            assigned_expression, text, constants, language)
                else:
                    raw_path = None
                if raw_path is None:
                    calls.append({'file': rel, 'line': text.count('\n', 0, match.start()) + 1,
                                  'column': match.start() - text.rfind('\n', 0, match.start()),
                                  'symbol': None, 'reason': 'dynamic or unsupported URL'})
                    continue
            location = _normalise_url(raw_path, True)
            if 'reason' in location:
                calls.append({'file': rel, 'line': text.count('\n', 0, match.start()) + 1,
                              'column': match.start() - text.rfind('\n', 0, match.start()),
                              'symbol': None, 'reason': location['reason']})
                continue
            calls.append({'method': method.upper(), 'path': location['path'], 'client': f'{language} HTTP client',
                          'file': rel, 'line': text.count('\n', 0, match.start()) + 1,
                          'column': match.start() - text.rfind('\n', 0, match.start()), 'symbol': None,
                          'evidence_type': 'static', 'source': 'text-client-adapter', 'confidence': 'inferred',
                          'note': 'literal client pattern or single-assignment URL alias; receiver, lexical scope, URL origin and runtime dispatch are not verified'})
    for pattern, fixed_method in _TEXT_CLIENT_PATTERNS.get(language, ()):
        prefix_pattern = pattern.split(r"[\'\"]", 1)[0]
        for prefix_match in re.finditer(prefix_pattern, text, re.I):
            if language == 'haskell' and inside_haskell_string(prefix_match.start()):
                continue
            argument = _text_call_argument(text, prefix_match.end())
            if not argument or re.fullmatch(r'''@?(['\"])[^'\"\\\r\n]*\1''', argument, re.S):
                continue
            if re.fullmatch(r'\$?[A-Za-z_]\w*', argument):
                continue
            template_path = _text_dynamic_url_template_expression(argument, text, constants, language)
            if template_path is None:
                calls.append({'file': rel, 'line': text.count('\n', 0, prefix_match.start()) + 1,
                              'column': prefix_match.start() - text.rfind('\n', 0, prefix_match.start()),
                              'symbol': None, 'reason': 'dynamic or unsupported URL'})
                continue
            if fixed_method:
                method = (prefix_match.group(1).upper()
                          if language == 'haskell' and 'parseRequest' not in pattern else fixed_method)
            elif language in {'pascal', 'ada'}:
                method = prefix_match.group(1).upper()
            elif language == 'vb':
                verb = re.match(r'^(GET|POST|PUT|PATCH|DELETE)', prefix_match.group(1), re.I)
                method = verb.group(1).upper() if verb else None
            else:
                method = prefix_match.group(1).upper()
            if language == 'nim' and method == 'GETCONTENT':
                method = 'GET'
            location = _normalise_url(template_path, True)
            if 'reason' in location:
                calls.append({'file': rel, 'line': text.count('\n', 0, prefix_match.start()) + 1,
                              'column': prefix_match.start() - text.rfind('\n', 0, prefix_match.start()),
                              'symbol': None, 'reason': location['reason']})
                continue
            calls.append({'method': method, 'path': location['path'], 'client': f'{language} HTTP client',
                          'file': rel, 'line': text.count('\n', 0, prefix_match.start()) + 1,
                          'column': prefix_match.start() - text.rfind('\n', 0, prefix_match.start()),
                          'symbol': None, 'evidence_type': 'static', 'source': 'text-client-adapter',
                          'confidence': 'inferred',
                          'note': 'statically anchored URL expression; dynamic components are inferred parameters'})
    unique = {}
    for call in calls:
        if 'reason' in call:
            unique.setdefault((call['line'], call['column'], call['reason']), call)
        else:
            unique.setdefault((call['line'], call['method'], call['path']), call)
    return list(unique.values())


_WEBSOCKET_PATTERNS = (
    r'\bnew\s+WebSocket\s*\(\s*[\'\"]([^\'\"]+)',
    r'\b(?:websockets?\s*\.\s*(?:connect|create_connection)|WebSocketApp)\s*\(\s*[\'\"]([^\'\"]+)',
    r'\bwebsocket\s*\.\s*(?:DefaultDialer\s*\.\s*)?(?:Dial|DialContext)\s*\(\s*[\'\"]([^\'\"]+)',
    r'\b(?:connect_async|connect)\s*\(\s*[\'\"]((?:wss?|https?)://[^\'\"]+)',
    r'\bbuildAsync\s*\(\s*URI\s*\.\s*create\s*\(\s*[\'\"]([^\'\"]+)',
    r'\bConnectAsync\s*\(\s*new\s+Uri\s*\(\s*[\'\"]([^\'\"]+)',
    r'\bwebSocketTask\s*\(\s*with\s*:\s*URL\s*\(\s*string\s*:\s*[\'\"]([^\'\"]+)',
    r'\b(?:Pawl\\connect|Ratchet\\Client\\connect)\s*\(\s*[\'\"]([^\'\"]+)',
)


def _normalise_websocket_url(value: str) -> dict:
    if value.startswith('//'):
        return {'reason': 'URL is not root-relative'}
    if re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:', value):
        try:
            parsed = urlsplit(value)
        except ValueError:
            return {'reason': 'dynamic or unsupported URL'}
        if parsed.scheme.lower() not in {'ws', 'wss', 'http', 'https'} or not parsed.netloc:
            return {'reason': 'URL is not a WebSocket URL'}
        return {'path': (parsed.path or '/') + _safe_query_suffix(parsed.query), 'confidence': 'inferred', 'note': 'WebSocket origin is not verified'}
    if not value.startswith('/') or value.startswith('//'):
        return {'reason': 'URL is not root-relative'}
    value = value.split('#', 1)[0]
    path, _separator, query = value.partition('?')
    return {'path': path + _safe_query_suffix(query), 'confidence': 'inferred',
            'note': 'WebSocket path is static; connection origin and runtime dispatch are not verified'}


def _is_test_source(path: str) -> bool:
    parts = {part.lower() for part in Path(path).parts}
    name = Path(path).name.lower()
    return (
        bool(parts & {'test', 'tests', '__tests__', '__test__', 'e2e', 'spec', 'specs', 'integration_tests', 'integrationtests'})
        or bool(re.search(r'(?:^|[._-])(test|tests|spec|e2e)(?:[._-]|$)', name))
        or bool(re.match(r'^(test|spec|e2e)[A-Z]', Path(path).name))
        or bool(re.match(r'^(Test|Tests|Spec|E2E)[A-Z]', Path(path).name))
        or bool(re.search(r'(?:Test|Tests|Spec|E2E)\.[^.]+$', Path(path).name))
    )


def _extract_websocket_calls(source: bytes, rel: str) -> list[dict]:
    text = source.decode('utf-8', 'replace')
    if b'ClientWebSocket' not in source and b'newWebSocketBuilder' not in source:
        active_patterns = _WEBSOCKET_PATTERNS[:4] + _WEBSOCKET_PATTERNS[6:]
    else:
        active_patterns = _WEBSOCKET_PATTERNS
    calls, seen = [], set()
    for pattern in active_patterns:
        for match in re.finditer(pattern, text):
            location = _normalise_websocket_url(match.group(1))
            if 'reason' in location:
                continue
            line = text.count('\n', 0, match.start()) + 1
            key = (line, location['path'])
            if key in seen:
                continue
            seen.add(key)
            calls.append({'method': 'WEBSOCKET', 'path': location['path'], 'client': 'WebSocket client',
                          'file': rel, 'line': line, 'column': match.start() - text.rfind('\n', 0, match.start()),
                          'symbol': None, 'evidence_type': 'static', 'source': 'websocket-client-pattern',
                          'confidence': 'inferred', 'note': location['note']})
    return calls


def match_websocket_calls(calls, endpoints):
    routes = []
    for index, endpoint in enumerate(endpoints.get('endpoints') or []):
        if (endpoint.get('method') or '').upper() != 'WEBSOCKET' or endpoint.get('unresolved'):
            continue
        shape = parse_template(endpoint.get('path'), preserve_middle_rest=True)
        if shape is not None:
            routes.append((index, endpoint, shape))
    links = []
    for call in calls:
        route_path = call['path'].split('?', 1)[0]
        found = [(index, endpoint, shape) for index, endpoint, shape in routes
                 if _compatible(route_path, shape)]
        for index, endpoint, _shape in found:
            links.append({'call_file': call['file'], 'call_line': call['line'], 'call_column': call.get('column'),
                          'client': call['client'], 'path': call['path'], 'endpoint_index': index,
                          'endpoint_file': endpoint['file'], 'endpoint_line': endpoint['line'],
                          'endpoint_path': endpoint['path'], 'endpoint_method': endpoint.get('method'),
                          'endpoint_framework': endpoint.get('framework'),
                          'evidence_type': 'static-candidate', 'source': call['source'], 'confidence': 'inferred',
                          'endpoint_confidence': endpoint.get('confidence'), 'ambiguous': len(found) > 1,
                          'call_is_test': call.get('is_test', False),
                          **({'call_repository': call['repository']} if call.get('repository') else {}),
                          **({'endpoint_repository': endpoint['repository']} if endpoint.get('repository') else {}),
                          'note': 'matching WebSocket path is a static candidate; origin, upgrade negotiation and runtime connection are unverified'})
    return links


def _text(node, source):
    return source[node.start_byte:node.end_byte].decode('utf-8', 'replace') if node else ''


def _relative_reference(rel, reference):
    """Resolve an import reference such as '../api/client' against the importing file, as a normalised repository path."""
    return posixpath.normpath(posixpath.join(posixpath.dirname(rel), reference))


_MAX_RUBY_REQUIRES = 500  # require_relative lines examined per Ruby file


def _ruby_module_name(path):
    """The first top-level module declared in a Ruby file."""
    try:
        with open(path, 'rb') as handle:
            text = handle.read().decode('utf-8', 'replace')
    except OSError:
        return None
    return re.search(r'(?m)^\s*module\s+([A-Z]\w*)', text)


_MAX_DATA_DEPTH = 32  # nesting levels read from repository data files (JSON, YAML, TOML)
_MAX_UP = 400  # enclosing nodes examined per call site; real code nests far less, hostile code can nest without end


def _parent_of_type(node, types):
    """Return the nearest matching ancestor, with a fixed bound for hostile trees."""
    parent = getattr(node, 'parent', None)
    hops = 0
    while parent is not None and hops < _MAX_UP:
        if parent.type in types:
            return parent
        parent = parent.parent
        hops += 1
    return None


def _symbol(node, source):
    parent = node.parent
    hops = 0
    while parent and hops < _MAX_UP:
        hops += 1
        if parent.type in {'arrow_function', 'function_expression'} and parent.parent and parent.parent.type == 'variable_declarator':
            name = parent.parent.child_by_field_name('name')
            if name and name.type == 'identifier':
                return _text(name, source)
        if parent.type in _SYMBOLS:
            name = parent.child_by_field_name('name')
            if name:
                return _text(name, source)
        parent = parent.parent
    return None


def _attach_missing_call_symbols(repo_path, calls, source_files):
    """Recover enclosing symbols for adapters that only emit source coordinates."""
    by_file = defaultdict(list)
    for call in calls:
        if not call.get('symbol'):
            by_file[call.get('file', '')].append(call)
    call_types = {'call', 'call_expression', 'invocation_expression', 'scoped_call_expression',
                  'member_call_expression', 'method_invocation'}
    paths = {path.relative_to(repo_path).as_posix(): path for path in source_files}
    for rel, missing in by_file.items():
        path = paths.get(rel)
        language = _LANGUAGES.get(path.suffix.lower()) if path is not None else None
        if language is None:
            continue
        try:
            source = read_bytes_or_none(path)
            if source is None:
                continue
            root = Parser(language[1]).parse(source).root_node
        except (OSError, ValueError, RecursionError):
            continue
        candidates = []
        pending = [root]
        while pending:
            node = pending.pop()
            pending.extend(reversed(node.named_children))
            if node.type not in call_types:
                continue
            symbol = _symbol(node, source)
            if symbol:
                candidates.append((node.start_point.row + 1, node.start_point.column + 1, symbol))
        by_line = defaultdict(list)
        for line, column, symbol in candidates:
            by_line[line].append((column, symbol))
        for call in missing:
            nearby = by_line.get(call.get('line'), [])
            if not nearby:
                continue
            column = call.get('column') or 1
            distance = min(abs(candidate_column - column) for candidate_column, _symbol_name in nearby)
            best = {name for candidate_column, name in nearby if abs(candidate_column - column) == distance}
            if distance <= 12 and len(best) == 1:
                call['symbol'] = next(iter(best))


def _literal(node, source):
    """Decode only plain literals; template interpolations become a segment marker."""
    if node is None:
        return None
    text = _text(node, source)
    if node.type in {'string', 'string_literal', 'line_string_literal', 'encapsed_string', 'interpreted_string_literal'} and len(text) >= 2 and text[0] in "'\"" and text[-1] == text[0]:
        inner = text[1:-1]
        # Backslash escapes, Python string interpolation and concatenation need
        # language evaluation; rejecting them avoids manufacturing paths.
        return inner if '\\' not in inner and '${' not in inner and '#{' not in inner and not (node.type == 'encapsed_string' and '$' in inner) else None
    if node.type == 'raw_string_literal':
        if len(text) >= 2 and text[0] == '`' and text[-1] == '`':
            return text[1:-1]
        # C++ raw strings use R"delimiter(contents)delimiter" and do not
        # interpret escapes. Keep the delimiter pairing exact.
        raw = re.fullmatch(r'(?:u8|u|U|L)?R"([^ ()\\\t\r\n]{0,16})\((.*)\)\1"', text, re.S)
        if raw:
            return raw.group(2)
    if node.type == 'template_string':
        parts = []
        for child in node.named_children:
            if child.type == 'string_fragment':
                part = _text(child, source)
                if '\\' in part:
                    return None
                parts.append(part)
            elif child.type == 'template_substitution':
                parts.append('{param}')
            else:
                return None
        return ''.join(parts)
    return None


def _class_fields(node):
    parent = node.parent
    hops = 0
    while parent is not None and parent.type not in {'class_declaration', 'class'} and hops < _MAX_UP:
        parent = parent.parent
        hops += 1
    if parent is None or parent.type not in {'class_declaration', 'class'}:
        return {}
    body = parent.child_by_field_name('body')
    fields = {}
    for child in body.named_children if body else ():
        if child.type not in {'public_field_definition', 'field_definition'}:
            continue
        name, value = child.child_by_field_name('name'), child.child_by_field_name('value')
        if name and value:
            key = name.text.decode('utf-8', 'replace')
            fields[key] = value if key not in fields else None
    return fields


def _resolve_url(node, source, fields, seen=frozenset(), constants=None, depth=0):
    """Resolve local string composition; unknown class bases remain symbolic."""
    if node is None or depth > 64:
        return None, False
    # FastAPI's reverse router lookup is resolvable only when the checked
    # repository has one route with this explicit name.
    if node.type == 'call' and constants:
        function = node.child_by_field_name('function')
        if function is not None and _text(function, source).endswith('.url_path_for'):
            arguments = node.child_by_field_name('arguments')
            values = arguments.named_children if arguments else []
            route_name = _literal(values[0], source) if values else None
            resolved = constants.get('__route_name__:' + str(route_name)) if route_name else None
            if resolved:
                return resolved, True
    env_name = _configured_env_name(node, source)
    if env_name and constants and 'env:' + env_name in constants:
        return constants['env:' + env_name], True
    if node.type == 'template_string':
        parts, inferred = [], False
        for child in node.named_children:
            if child.type == 'string_fragment':
                text = _text(child, source)
                if '\\' in text:
                    return None, False
                parts.append(text)
            elif child.type == 'template_substitution':
                expr = child.named_children[0] if child.named_children else None
                if expr is not None and _text(expr, source).startswith('this.'):
                    value, _ = _resolve_url(expr, source, fields, seen, constants, depth + 1)
                    parts.append(value if value is not None else '{base}')
                    inferred = True
                elif expr is not None and expr.type == 'identifier' and constants and _text(expr, source) in constants:
                    parts.append(constants[_text(expr, source)])
                    inferred = True
                elif expr is not None and constants and (env_name := _configured_env_name(expr, source)) and 'env:' + env_name in constants:
                    parts.append(constants['env:' + env_name])
                    inferred = True
                elif expr is not None and re.fullmatch(r'(?:process\.env|import\.meta\.env)\s*\[.*\]', _text(expr, source)):
                    return None, False
                else:
                    parts.append('{param}')
            else:
                return None, False
        return ''.join(parts), inferred
    if node.type == 'string_literal':
        raw_text = _text(node, source)
        content = raw_text[1:-1] if len(raw_text) >= 2 else ''
        matches = list(re.finditer(r'(?<!\\)\$(?:\{([^}]+)\}|([A-Za-z_]\w*))', content))
        if matches:
            parts, offset, inferred = [], 0, False
            for match in matches:
                parts.append(content[offset:match.start()])
                expression = match.group(1) or match.group(2)
                key_match = re.search(r'(?:\.([A-Za-z_]\w*)|\[\s*[\'\"]([^\'\"]+)[\'\"]\s*\])$', expression)
                key = key_match.group(1) or key_match.group(2) if key_match else expression
                value = constants.get(key) or constants.get(_canonical_config_key(key))
                parts.append(value if value is not None else '{param}')
                inferred = True
                offset = match.end()
            parts.append(content[offset:])
            return ''.join(parts), inferred
    if node.type in {'string', 'line_string_literal', 'multiline_string_literal', 'interpolated_string_expression'} and any(
            child.type in {'interpolation', 'interpolated_expression'} for child in node.named_children):
        parts, inferred = [], False
        for child in node.named_children:
            if child.type in {'string_content', 'string_fragment', 'line_str_text', 'multiline_str_text'}:
                value = _text(child, source)
                if '\\' in value:
                    return None, False
                parts.append(value)
            elif child.type in {'interpolation', 'interpolated_expression'}:
                expression = next((item for item in reversed(child.named_children)
                                   if item.type not in {'interpolation_brace'}), None)
                resolved, _ = _resolve_url(expression, source, fields, seen, constants, depth + 1) if expression else (None, False)
                if resolved is None:
                    parts.append('{param}')
                    inferred = True
                else:
                    parts.append(resolved)
                    inferred = True
        return ''.join(parts), inferred
    literal = _literal(node, source)
    if literal is not None:
        return literal, False
    reference = _text(node, source).strip().lstrip('$')
    if constants and reference in constants:
        return constants[reference], True
    if node.type == 'parenthesized_expression' and len(node.named_children) == 1:
        return _resolve_url(node.named_children[0], source, fields, seen, constants, depth + 1)
    if node.type in {'try_expression', 'await_expression'} and node.named_children:
        return _resolve_url(node.named_children[0], source, fields, seen, constants, depth + 1)
    if node.type == 'postfix_expression' and len(node.named_children) == 2 and node.named_children[-1].type == 'bang':
        return _resolve_url(node.named_children[0], source, fields, seen, constants, depth + 1)
    if node.type in {'identifier', 'variable_name'} and constants:
        variable_name = _text(node, source).lstrip('$')
        if variable_name in constants:
            return constants[variable_name], True
        configured_name = _canonical_config_key(variable_name)
        if configured_name in constants:
            return constants[configured_name], True
    if constants and not _text(node, source).startswith('this.'):
        configured_name = _configured_key_name(node, source)
        if configured_name in constants:
            return constants[configured_name], True
    if node.type == 'member_expression':
        text = _text(node, source)
        match = re.fullmatch(r'this\.([A-Za-z_$][\w$]*)', text)
        if match:
            name = match.group(1)
            if name in seen:
                return None, True
            value = fields.get(name)
            if value is None:
                return '{base}', True
            resolved, _ = _resolve_url(value, source, fields, seen | {name}, constants, depth + 1)
            return (resolved if resolved is not None else '{base}'), True
    if node.type == 'member_access_expression' and _text(node.child_by_field_name('name'), source) == 'Uri':
        receiver = node.child_by_field_name('expression')
        if receiver is not None and receiver.type == 'object_creation_expression':
            resolved = _csharp_uri_builder_from_creation(receiver, source, constants)
            return resolved, resolved is not None
    if node.type in {'binary_expression', 'binary_operator', 'binary', 'additive_expression'}:
        left = node.child_by_field_name('left') or node.child_by_field_name('lhs')
        right = node.child_by_field_name('right') or node.child_by_field_name('rhs')
        if left and right and source[left.end_byte:right.start_byte].strip() in {b'+', b'.'}:
            a, ai = _resolve_url(left, source, fields, seen, constants, depth + 1)
            b, bi = _resolve_url(right, source, fields, seen, constants, depth + 1)
            # Keep a statically anchored path when one side is request data.
            # The unknown value may contain a slash at runtime, so the result
            # is only an inferred candidate and never proof of route identity.
            if a is not None or b is not None:
                if a is None:
                    a = '{param}'
                    ai = True
                if b is None:
                    b = '{param}'
                    bi = True
                combined = a + b
                if not combined.startswith('/') and not re.match(r'^https?://', combined, re.I):
                    return None, False
                return combined, ai or bi
    if node.type == 'method_invocation':
        method = _text(node.child_by_field_name('name'), source)
        receiver = node.child_by_field_name('object')
        arguments = node.child_by_field_name('arguments')
        values = arguments.named_children if arguments else []
        values = [value.named_children[-1] if value.type == 'argument' and value.named_children else value
                  for value in values]
        if method == 'create' and _text(receiver, source).split('.')[-1] == 'URI' and values:
            return _resolve_url(values[0], source, fields, seen, constants, depth + 1)
        if method == 'resolve' and values:
            base, _ = _resolve_url(receiver, source, fields, seen, constants, depth + 1)
            relative, _ = _resolve_url(values[0], source, fields, seen, constants, depth + 1)
            if base is not None and relative is not None:
                return urljoin(base, relative), True
        if b'URIBuilder' in source and method in {'setPath', 'setPathSegments'} and values:
            base, _ = _resolve_url(receiver, source, fields, seen, constants, depth + 1)
            resolved = [_resolve_url(value, source, fields, seen, constants, depth + 1)[0] for value in values]
            if all(value is not None for value in resolved):
                path = '/'.join(str(value).strip('/') for value in resolved) if method == 'setPathSegments' else resolved[0]
                if not path.startswith('/'):
                    path = '/' + path
                if base:
                    parts = urlsplit(base)
                    if parts.scheme and parts.netloc:
                        return parts._replace(path=path, query='', fragment='').geturl(), True
                return path, True
        if b'URIBuilder' in source and method == 'build':
            return _resolve_url(receiver, source, fields, seen, constants, depth + 1)
    if node.type == 'object_creation_expression':
        uri_type = _text(node.child_by_field_name('type'), source)
        if uri_type.split('.')[-1] == 'URIBuilder' and b'URIBuilder' in source:
            arguments = node.child_by_field_name('arguments')
            values = arguments.named_children if arguments else []
            if values:
                value = values[0].named_children[-1] if values[0].type == 'argument' and values[0].named_children else values[0]
                return _resolve_url(value, source, fields, seen, constants, depth + 1)
            return None, False
        uri_names = {'Uri', 'System.Uri'}
        if uri_type not in uri_names and 'Uri' in uri_type and b'using' in source:
            source_text = source.decode('utf-8', 'replace') if isinstance(source, (bytes, bytearray)) else source
            uri_names.update(re.findall(r'(?m)^\s*using\s+(\w+)\s*=\s*(?:System\.)?Uri\s*;', source_text))
        if uri_type not in uri_names:
            uri_type = ''
    else:
        uri_type = ''
    if uri_type:
        arguments = node.child_by_field_name('arguments')
        values = arguments.named_children if arguments else []
        values = [value.named_children[-1] if value.type == 'argument' and value.named_children else value
                  for value in values]
        if len(values) == 1:
            return _resolve_url(values[0], source, fields, seen, constants, depth + 1)
        if len(values) == 2:
            base, _ = _resolve_url(values[0], source, fields, seen, constants, depth + 1)
            relative, _ = _resolve_url(values[1], source, fields, seen, constants, depth + 1)
            if base is not None and relative is not None:
                return urljoin(base, relative), True
    if node.type == 'call_expression':
        function = node.child_by_field_name('function')
        function_name = _text(function, source)
        arguments = node.child_by_field_name('arguments')
        values = arguments.named_children if arguments else []
        values = [value.named_children[-1] if value.type in {'argument', 'value_argument'} and value.named_children else value
                  for value in values]
        if function is not None and function.type == 'field_expression' and _text(function.child_by_field_name('field'), source) in {'unwrap', 'expect'}:
            return _resolve_url(function.child_by_field_name('value'), source, fields, seen, constants, depth + 1)
        if function_name.endswith('.JoinPath') and b'net/url' in source:
            source_text = source.decode('utf-8', 'replace') if isinstance(source, (bytes, bytearray)) else source
            go_url_aliases = {match.group(1) or 'url' for match in re.finditer(
                r'''(?m)^\s*(?:(\w+)\s+)?["']net/url["']''', source_text)}
        else:
            go_url_aliases = set()
        if function_name in {alias + '.JoinPath' for alias in go_url_aliases} and len(values) >= 2:
            base, _ = _resolve_url(values[0], source, fields, seen, constants, depth + 1)
            elements = [_resolve_url(value, source, fields, seen, constants, depth + 1)[0]
                        for value in values[1:]]
            if base is not None and all(element is not None for element in elements):
                parts = urlsplit(base)
                path = '/'.join([parts.path.rstrip('/'), *(element.strip('/') for element in elements)]).replace('//', '/')
                return parts._replace(path=path or '/', query='', fragment='').geturl(), True
        rust_url_types = {'Url', 'url::Url'}
        if ('::parse' in function_name or (function is not None and function.type == 'field_expression'
                and _text(function.child_by_field_name('field'), source) == 'join')) and b'url::Url' in source:
            source_text = source.decode('utf-8', 'replace') if isinstance(source, (bytes, bytearray)) else source
            rust_url_types.update(re.findall(r'(?m)^\s*use\s+url::Url\s+as\s+(\w+)\s*;', source_text))
        if function_name in {name + '::parse' for name in rust_url_types} and values:
            return _resolve_url(values[0], source, fields, seen, constants, depth + 1)
        if function is not None and function.type == 'field_expression' and _text(function.child_by_field_name('field'), source) == 'join' and values:
            receiver = function.child_by_field_name('value')
            receiver_text = _text(receiver, source)
            if any(name + '::parse' in receiver_text for name in rust_url_types):
                base, _ = _resolve_url(receiver, source, fields, seen, constants, depth + 1)
                relative, _ = _resolve_url(values[0], source, fields, seen, constants, depth + 1)
                if base is not None and relative is not None:
                    return urljoin(base, relative), True
    python_function = _text(node.child_by_field_name('function'), source) if node.type == 'call' else ''
    python_urljoin_names = {'urljoin', 'url.join', 'urllib.parse.urljoin'}
    if node.type == 'call' and python_function not in python_urljoin_names and b'urllib.parse' in source:
        source_text = source.decode('utf-8', 'replace') if isinstance(source, (bytes, bytearray)) else source
        python_urljoin_names.update(alias or 'urljoin' for alias in re.findall(
            r'(?m)^\s*from\s+urllib\.parse\s+import\s+urljoin(?:\s+as\s+(\w+))?', source_text))
        python_urljoin_names.update(alias + '.urljoin' for alias in re.findall(
            r'(?m)^\s*import\s+urllib\.parse\s+as\s+(\w+)', source_text))
    if node.type == 'call' and python_function in python_urljoin_names:
        args = node.child_by_field_name('arguments')
        values = args.named_children if args else []
        if len(values) >= 2:
            base_node = values[0].named_children[-1] if values[0].type == 'argument' and values[0].named_children else values[0]
            path_node = values[1].named_children[-1] if values[1].type == 'argument' and values[1].named_children else values[1]
            base, _ = _resolve_url(base_node, source, fields, seen, constants, depth + 1)
            path, _ = _resolve_url(path_node, source, fields, seen, constants, depth + 1)
            if path is not None and path.startswith('/'):
                return path, True
            if base is not None and path is not None:
                return urljoin(base, path), True
    if node.type == 'new_expression' and _text(node.child_by_field_name('constructor'), source).split('.')[-1] == 'URL':
        args = node.child_by_field_name('arguments')
        values = args.named_children if args else []
        path_node = values[0] if values else None
        if path_node is not None and path_node.type == 'argument' and path_node.named_children:
            path_node = path_node.named_children[-1]
        path_value, _ = _resolve_url(path_node, source, fields, seen, constants, depth + 1)
        if path_value is None:
            return None, False
        if len(values) > 1:
            base_node = values[1]
            if base_node.type == 'argument' and base_node.named_children:
                base_node = base_node.named_children[-1]
            base_value, _ = _resolve_url(base_node, source, fields, seen, constants, depth + 1)
            if base_value is not None:
                if path_value.startswith('/'):
                    joined = path_value
                else:
                    joined = urljoin(base_value, path_value)
                return joined, True
        if path_value.startswith('/'):
            return path_value, True
        return None, False
    return None, False


def _canonical_config_key(name):
    name = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', name)
    return re.sub(r'[^A-Za-z0-9]+', '_', name).strip('_').upper()


def _configured_key_name(node, source):
    text = _text(node, source).strip()
    match = re.search(r'(?:\.|::|->)([A-Za-z_$][\w$]*)$|\[\s*[\'\"]([^\'\"]+)[\'\"]\s*\]$', text)
    if not match:
        accessor = re.search(r'''(?:getString|getProperty|get|GetString|Get|GetValue|GetSection)\s*\(\s*[\'\"]([^\'\"]+)[\'\"]\s*\)\s*$''', text)
        if accessor:
            key = accessor.group(1)
            canonical = _canonical_config_key(key)
            return canonical if re.search(r'(?:URL|URI|BASE|ENDPOINT|HOST|ORIGIN)', canonical) else None
    if not match:
        return None
    key = match.group(1) or match.group(2)
    canonical = _canonical_config_key(key)
    if not re.search(r'(?:URL|URI|BASE|ENDPOINT|HOST|ORIGIN)', canonical):
        return None
    return canonical


def _structured_url_values(text, suffix):
    """Read only URL-named scalar settings from repository-local data files."""
    values = {}

    def add(name, value):
        if not isinstance(name, str) or not isinstance(value, str):
            return
        canonical = _canonical_config_key(name)
        if len(canonical.split('_')) < 2 or not re.search(r'(?:^|_)(?:URLS?|URI|BASE|ENDPOINT|HOST|ORIGIN)(?:_|$)', canonical):
            return
        value = value.strip().strip('\"\'')
        if value.startswith('/') or re.match(r'^https?://', value, re.I):
            values.setdefault(canonical, set()).add(value)

    visited = set()

    def visit(item, prefix=()):
        # A hostile data file can nest without end: stop long before Python's own recursion limit.
        if not isinstance(item, dict) or id(item) in visited or len(prefix) > _MAX_DATA_DEPTH:
            return
        visited.add(id(item))
        for key, value in item.items():
            if isinstance(value, dict):
                visit(value, (*prefix, str(key)))
            elif isinstance(value, list):
                for index, entry in enumerate(value):
                    add('_'.join((*prefix, str(key), str(index))), entry)
            else:
                add(key, value)
                if prefix:
                    add('_'.join((*prefix, str(key))), value)

    if suffix == '.json':
        try:
            visit(json.loads(text))
        except (ValueError, TypeError, RecursionError):
            pass
    elif suffix == '.toml':
        try:
            import tomllib
            visit(tomllib.loads(text))
        except (ImportError, ValueError, TypeError, RecursionError):
            pass
    elif suffix in {'.yaml', '.yml'}:
        try:
            import yaml
        except ImportError:
            yaml = None
        if yaml is None:
            for match in re.finditer(r'''(?m)^[ \t]*([A-Za-z_][\w.-]*)[ \t]*:[ \t]*([^\n#]+)[ \t]*(?:#.*)?\r?$''', text):
                add(match.group(1), match.group(2))
        else:
            class UniqueKeyLoader(yaml.SafeLoader):
                pass

            def construct_unique_mapping(loader, node, deep=False):
                mapping = {}
                for key_node, value_node in node.value:
                    key = loader.construct_object(key_node, deep=deep)
                    if key in mapping:
                        raise ValueError('duplicate YAML key')
                    mapping[key] = loader.construct_object(value_node, deep=deep)
                return mapping

            UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct_unique_mapping)
            try:
                visit(yaml.load(text, Loader=UniqueKeyLoader))  # nosec B506 - UniqueKeyLoader subclasses yaml.SafeLoader
            except (yaml.YAMLError, ValueError, TypeError, RecursionError):
                pass
    elif suffix in {'.ini', '.properties', '.conf'}:
        for match in re.finditer(r'''(?m)^[ \t]*([A-Za-z_][\w./\[\]-]*)[ \t]*[=:][ \t]*([^\n#;]+)''', text):
            add(match.group(1), match.group(2))
    return values


def _static_url_expression(expression, constants):
    """Evaluate a URL constant expression containing only literals and known names."""
    tokens, index = [], 0
    while index < len(expression):
        if expression[index].isspace():
            index += 1
            continue
        if expression[index] in {'"', "'"}:
            quote = expression[index]
            end = expression.find(quote, index + 1)
            if end < 0 or '\\' in expression[index:end + 1]:
                return None
            tokens.append(('value', expression[index + 1:end]))
            index = end + 1
            continue
        if expression[index] in {'+', '.'}:
            tokens.append(('operator', expression[index]))
            index += 1
            continue
        if expression[index] == ';':
            if expression[index + 1:].strip():
                return None
            break
        match = re.match(r'[A-Z][A-Z0-9_]*', expression[index:])
        if match:
            value = constants.get(match.group(0))
            if value is None:
                return None
            tokens.append(('value', value))
            index += len(match.group(0))
            continue
        return None
    if not tokens or tokens[0][0] != 'value' or tokens[-1][0] != 'value':
        return None
    if any(tokens[pos][0] != 'operator' or tokens[pos + 1][0] != 'value'
           for pos in range(1, len(tokens) - 1, 2)):
        return None
    value = ''.join(token[1] for token in tokens if token[0] == 'value')
    return value if value.startswith('/') or re.match(r'^https?://', value, re.I) else None


def _configured_env_name(node, source):
    text = node.strip() if isinstance(node, str) else _text(node, source).strip()
    source_text = source.decode('utf-8', 'replace') if isinstance(source, (bytes, bytearray)) else source
    computed = re.fullmatch(r'(?:process\.env|import\.meta\.env)\[\s*([A-Za-z_$][\w$]*)\s*\]', text)
    if computed:
        key_name = computed.group(1)
        source_text = source.decode('utf-8', 'replace') if isinstance(source, (bytes, bytearray)) else source
        declaration = re.compile(
            rf'''(?m)^[ \t]*(?:export\s+)?(?:const|let|var)\s+{re.escape(key_name)}\s*=\s*(['"])([A-Za-z_][\w]*)\1\s*;?[ \t]*\r?$'''
        )
        assignments = re.findall(r"(?m)^[ \t]*(?:(?:export\s+)?(?:const|let|var)\s+)?" + re.escape(key_name) + r"\s*=", source_text)
        values = list(declaration.finditer(source_text))
        if len(assignments) == 1 and len(values) == 1:
            return values[0].group(2)
    # Common bundler and Node patterns first bind the environment object or
    # destructure one key before using it in client configuration.
    access = re.fullmatch(r'([A-Za-z_$][\w$]*)\.([A-Za-z_][\w$]*)', text)
    if access:
        alias, env_name = access.groups()
        declaration = re.compile(
            rf'(?m)^[ \t]*(?:export\s+)?(?:const|let|var)\s+{re.escape(alias)}\s*=\s*(import\.meta\.env|process\.env)\s*;?[ \t]*\r?$'
        )
        assignments = re.findall(r'(?m)^[ \t]*(?:(?:export\s+)?(?:const|let|var)\s+)?'
                                  + re.escape(alias) + r'\s*=', source_text)
        roots = list(declaration.finditer(source_text))
        if len(assignments) == 1 and len(roots) == 1:
            return env_name
    computed_alias = re.fullmatch(r'([A-Za-z_$][\w$]*)(\s*\[.*\])', text)
    if computed_alias:
        alias, suffix = computed_alias.groups()
        declaration = re.compile(
            rf'(?m)^[ \t]*(?:export\s+)?(?:const|let|var)\s+{re.escape(alias)}\s*=\s*(import\.meta\.env|process\.env)\s*;?[ \t]*\r?$'
        )
        assignments = re.findall(r'(?m)^[ \t]*(?:(?:export\s+)?(?:const|let|var)\s+)?'
                                  + re.escape(alias) + r'\s*=', source_text)
        roots = list(declaration.finditer(source_text))
        if len(assignments) == 1 and len(roots) == 1:
            return _configured_env_name(roots[0].group(1) + suffix, source)
    if re.fullmatch(r'[A-Za-z_$][\w$]*', text):
        matches = []
        destructure = re.compile(
            r'(?m)^[ \t]*(?:export\s+)?(?:const|let|var)\s*\{([^{}]*)\}\s*=\s*(import\.meta\.env|process\.env)\s*;?[ \t]*\r?$'
        )
        for declaration in destructure.finditer(source_text):
            for item in declaration.group(1).split(','):
                binding = re.fullmatch(r'\s*([A-Za-z_$][\w$]*)(?:\s*:\s*([A-Za-z_$][\w$]*))?\s*', item)
                if binding and (binding.group(2) or binding.group(1)) == text:
                    matches.append(binding.group(1))
        assignments = re.findall(r'(?m)^[ \t]*(?:(?:export\s+)?(?:const|let|var)\s+)?'
                                  + re.escape(text) + r'\s*=', source_text)
        if len(matches) == 1 and len(assignments) == 0:
            return matches[0]
    patterns = (
        r'''Platform\.environment\s*\[\s*['"]([A-Za-z_][\w]*)['"]\s*\]\s*!?''',
        r'process\.env\.([A-Za-z_][\w]*)',
        r'import\.meta\.env\.([A-Za-z_][\w]*)',
        r'''(?:process\.env|import\.meta\.env)\[\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\]''',
        r'(?:os\.)?environ\s*\[\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\]',
        r'(?:os\.)?getenv\s*\(\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\)',
        r'(?:std::)?getenv\s*\(\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\)',
        r'(?:os\.)?Getenv\s*\(\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\)',
        r'(?:System\.)?getenv\s*\(\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\)',
        r'Environment\.GetEnvironmentVariable\s*\(\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\)',
        r'(?:NS)?ProcessInfo\.processInfo\.environment\s*\[\s*@?[\'"]([A-Za-z_][\w]*)[\'"]\s*\]',
        r'(?:std::env::var|env::var)\s*\(\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\)',
        r'ENV\s*\[\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\]|ENV\.fetch\s*\(\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\)',
        r'\$ENV\s*\{\s*[\'"]?([A-Za-z_][\w]*)[\'"]?\s*\}',
        r'os:getenv\s*\(\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\)',
        r'System/getenv\s+[\'"]([A-Za-z_][\w]*)[\'"]',
        r'lookupEnv\s+[\'"]([A-Za-z_][\w]*)[\'"]',
        r'Sys\.getenv\s*\(\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\)',
        r'Sys\.getenv\s+[\'"]([A-Za-z_][\w]*)[\'"]',
        r'(?:std\.)?process\.getEnvVar(?:Owned)?\s*\([^,]+,\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\)(?:\s+catch\s+\w+)?',
        r'GetEnvironmentVariable\s*\(\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\)',
        r'Ada\.Environment_Variables\.Value\s*\(\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*\)',
        r'getenv\s*\(\s*[\'"]([A-Za-z_][\w]*)[\'"]\s*,\s*[A-Za-z_]\w*\s*\)',
    )
    for pattern in patterns:
        match = re.fullmatch(pattern, text, re.I)
        if match:
            return next((group for group in match.groups() if group is not None), None)
    return None


def _text_call_argument(source, start):
    """Read a call's first argument without evaluating nested expressions."""
    depth, quote, escaped = 0, None, False
    index = start
    while index < len(source):
        char = source[index]
        if quote:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == quote:
                quote = None
        elif char in {'"', "'", '`'}:
            quote = char
        elif char in '([{':
            depth += 1
        elif char in ')]}':
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and char == ',':
            break
        index += 1
    return source[start:index].strip()


def _text_assignment_expression(source, start):
    """Read one assignment expression up to a top-level delimiter."""
    depth, quote, escaped = 0, None, False
    index = start
    while index < len(source):
        char = source[index]
        if quote:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == quote:
                quote = None
        elif char in {'"', "'", '`'}:
            quote = char
        elif char in '([{':
            depth += 1
        elif char in ')]}':
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and char in ',;\n#':
            break
        index += 1
    return source[start:index].strip()


def _text_environment_alias(name, source, constants):
    """Resolve a unique text-adapter variable assigned from a known URL setting."""
    if not constants:
        return None
    prolog_binding = re.compile(
        rf'''\bgetenv\s*\(\s*['"]([A-Za-z_]\w*)['"]\s*,\s*{re.escape(name.lstrip('$'))}\s*\)''', re.I)
    prolog_matches = list(prolog_binding.finditer(source))
    if len(prolog_matches) == 1:
        return constants.get('env:' + prolog_matches[0].group(1))
    declaration = re.compile(
        rf'''(?m)^[^\n;]*\b{re.escape(name.lstrip('$'))}\s*(?:<-|:=|=(?!=))''')
    assignments = list(declaration.finditer(source))
    if len(assignments) != 1:
        return None
    expression = _text_assignment_expression(source, assignments[0].end())
    return _text_configured_url_expression(expression, source, constants)


def _text_dynamic_url_alias(name, source, constants, language):
    """Resolve a unique local URL alias when dynamic pieces have a static path anchor."""
    variable = re.escape(name.lstrip('$'))
    declaration = re.compile(rf'''(?m)^[^\n;]*\b{variable}\s*(?:<-|:=|=(?!=))''')
    assignments = list(declaration.finditer(source))
    if len(assignments) != 1:
        return None
    expression = _text_assignment_expression(source, assignments[0].end())
    literal = re.fullmatch(r'''@?(['"])(.*?)\1''', expression, re.S)
    if literal:
        return _text_dynamic_url_template_expression(
            expression, source, constants, language)
    return _text_dynamic_url_template_expression(expression, source, constants, language)


def _split_text_url_expression(expression):
    """Split a small concatenation expression without splitting inside literals or calls."""
    parts, start, index, depth, quote, escaped = [], 0, 0, 0, None, False
    while index < len(expression):
        char = expression[index]
        if quote:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == quote:
                quote = None
            index += 1
            continue
        if char in {'"', "'", '`'}:
            quote = char
        elif char in '([{':
            depth += 1
        elif char in ')]}':
            depth = max(0, depth - 1)
        elif depth == 0 and char in '+&^' and not (char == '+' and expression[index:index + 2] == '++'):
            parts.append(expression[start:index].strip())
            start = index + 1
        elif depth == 0 and expression[index:index + 2] in {'<>', '++'}:
            parts.append(expression[start:index].strip())
            index += 1
            start = index + 1
        elif depth == 0 and char == '.' and (
                index + 1 < len(expression) and expression[index + 1] == '.'
                or index > 0 and expression[index - 1] == '.'
                or index > 0 and expression[index - 1].isspace()
                or index + 1 < len(expression) and expression[index + 1].isspace()):
            parts.append(expression[start:index].strip())
            if index + 1 < len(expression) and expression[index + 1] == '.':
                index += 1
            start = index + 1
        index += 1
    if parts:
        parts.append(expression[start:].strip())
        return parts
    return [expression.strip()]


def _split_text_arguments(expression):
    parts, start, index, depth, quote, escaped = [], 0, 0, 0, None, False
    while index < len(expression):
        char = expression[index]
        if quote:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == quote:
                quote = None
        elif char in {'"', "'", '`'}:
            quote = char
        elif char in '([{':
            depth += 1
        elif char in ')]}':
            depth = max(0, depth - 1)
        elif char == ',' and depth == 0:
            parts.append(expression[start:index].strip())
            start = index + 1
        index += 1
    parts.append(expression[start:].strip())
    return parts


def _split_text_space_arguments(expression):
    parts, start, index, depth, quote, escaped = [], 0, 0, 0, None, False
    while index < len(expression):
        char = expression[index]
        if quote:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == quote:
                quote = None
        elif char in {'"', "'", '`'}:
            quote = char
        elif char in '([{':
            depth += 1
        elif char in ')]}':
            depth = max(0, depth - 1)
        elif char.isspace() and depth == 0:
            if expression[start:index].strip():
                parts.append(expression[start:index].strip())
            while index + 1 < len(expression) and expression[index + 1].isspace():
                index += 1
            start = index + 1
        index += 1
    if expression[start:].strip():
        parts.append(expression[start:].strip())
    return parts


def _text_configured_url_expression(expression, source, constants):
    """Resolve literals and checked-in URL settings joined with common text operators."""
    value = expression.strip()
    if value.startswith('@') and len(value) > 1 and value[1] in {'"', "'"}:
        value = value[1:]
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'", '`'}:
        return value[1:-1] if '\\' not in value else None
    append = re.fullmatch(
        r'\[\s*(.*?)\s+stringByAppendingString\s*:\s*@?(["\'])(.*?)\2\s*\]', value, re.S)
    if append:
        base = _text_configured_url_expression(append.group(1), source, constants)
        return base + append.group(3) if base is not None else None
    clojure_str = re.fullmatch(r'\(\s*str\s+([\s\S]*)\)', value)
    wrapper = re.fullmatch(r'(paste0|str)\s*\((.*)\)', value, re.S)
    if clojure_str:
        terms = _split_text_space_arguments(clojure_str.group(1))
    elif wrapper:
        terms = (_split_text_arguments(wrapper.group(2)) if wrapper.group(1) == 'paste0'
                 else _split_text_space_arguments(wrapper.group(2)))
    else:
        terms = _split_text_url_expression(value)
    resolved = []
    for term in terms:
        term = term.strip()
        if term.startswith('(') and term.endswith(')'):
            inner = _text_configured_url_expression(term[1:-1], source, constants)
            if inner is None:
                return None
            resolved.append(inner)
            continue
        if term.startswith('@') and len(term) > 1 and term[1] in {'"', "'"}:
            term = term[1:]
        if len(term) >= 2 and term[0] == term[-1] and term[0] in {'"', "'", '`'}:
            if '\\' in term:
                return None
            resolved.append(term[1:-1])
            continue
        env_name = _configured_env_name(term, source)
        if env_name and constants and 'env:' + env_name in constants:
            resolved.append(constants['env:' + env_name])
            continue
        if constants and term in constants:
            resolved.append(constants[term])
            continue
        return None
    result = ''.join(resolved)
    return result if result.startswith('/') or re.match(r'^https?://', result, re.I) else None


def _text_dynamic_url_template_expression(expression, source, constants, language, literal_content=False, quote=None):
    """Keep anchored path literals and mark dynamic text-adapter values as parameters."""
    value = expression.strip()
    if language != 'clojure' and value.startswith('(') and value.endswith(')'):
        value = value[1:-1].strip()
    if literal_content:
        content = value
        quote = quote or '"'
    else:
        match = re.fullmatch(r'''@?(['"])(.*?)\1''', value, re.S)
        content = match.group(2) if match else None
        quote = match.group(1) if match else None
    if content is not None:
        if language in {'perl', 'julia'} and quote == '"':
            content = re.sub(r'\$(?:\{[^}]+\}|[A-Za-z_]\w*)', '{param}', content)
            if '{param}' in content:
                value = content
                if _text_has_static_url_anchor(value):
                    return value
        if literal_content and (content.startswith('/') or re.match(r'^https?://', content, re.I)):
            return content
        if language == 'vb' and value.startswith('$"') and value.endswith('"'):
            content = re.sub(r'\{[^{}]+\}', '{param}', value[2:-1])
            if '{param}' in content:
                return content if _text_has_static_url_anchor(content) else None
    configured = _text_configured_url_expression(expression, source, constants)
    if configured is not None:
        if language == 'dart':
            configured = re.sub(r'\$\{?([A-Za-z_]\w*)\}?', '{param}', configured)
        return configured

    zig_format = re.fullmatch(
        r'''(?:std\s*\.\s*)?fmt\s*\.\s*allocPrint\s*\(\s*[^,]+,\s*(['"])(.*?)\1\s*,\s*\.\s*\{([\s\S]*)\}\s*\)''',
        value)
    if language == 'zig' and zig_format:
        template = zig_format.group(2)
        template = re.sub(r'(?<!\{)\{[sdcxXbuo]?(?:\:[^{}]+)?\}(?!\})', '{param}', template)
        if '{param}' in template and _text_has_static_url_anchor(template):
            return template
        return None

    wrapper = re.fullmatch(r'(paste0|str)\s*\((.*)\)', value, re.S)
    clojure_str = re.fullmatch(r'\(\s*str\s+([\s\S]*)\)', value)
    if clojure_str:
        terms = _split_text_space_arguments(clojure_str.group(1))
    elif wrapper:
        terms = (_split_text_arguments(wrapper.group(2)) if wrapper.group(1) == 'paste0'
                 else _split_text_space_arguments(wrapper.group(2)))
    else:
        append = re.fullmatch(r'\[\s*(.*?)\s+stringByAppendingString\s*:\s*(.*?)\s*\]', value, re.S)
        if append:
            terms = [append.group(1), append.group(2)]
        else:
            terms = _split_text_url_expression(value)
    resolved, had_dynamic = [], False
    for term in terms:
        term = term.strip()
        known = _text_configured_url_expression(term, source, constants)
        if known is not None:
            resolved.append(known)
            continue
        quoted = re.fullmatch(r'''@?(['"])(.*?)\1''', term, re.S)
        if quoted:
            content = quoted.group(2)
            if language in {'perl', 'julia', 'dart'} and quoted.group(1) == '"':
                content = re.sub(r'\$(?:\{[^}]+\}|[A-Za-z_]\w*)', '{param}', content)
            if '{param}' not in content:
                return None
            resolved.append(content)
            had_dynamic = True
            continue
        if (re.fullmatch(r'\$?[A-Za-z_][\w!?*-]*(?:(?:->|::|\.)[A-Za-z_]\w*|\[[^\]\n]+\])*', term)
                or re.fullmatch(r'\$?[A-Za-z_][\w!?*-]*\s*\([^;\n]*\)', term)):
            resolved.append('{param}')
            had_dynamic = True
            continue
        return None
    result = ''.join(resolved)
    if not had_dynamic or not _text_has_static_url_anchor(result):
        return None
    return result


def _text_has_static_url_anchor(value):
    if not value.startswith('/'):
        return False
    prefix = value.split('{param}', 1)[0]
    if prefix.endswith('/'):
        return bool(prefix.strip('/'))
    return len(prefix.strip('/').split('/')) >= 2


def _repo_url_constants_and_env(repo: Path, source_files):
    """Build bounded URL constants from named imports, unique declarations, and example env files."""
    javascript_suffixes = {'.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.mts', '.cts'}
    supported = javascript_suffixes | {'.py'} | set(_TEXT_CLIENT_SUFFIXES) | set(_LANGUAGES)
    contents, declarations, environment_values, structured_values, qualified_declarations = {}, {}, {}, {}, {}
    ruby_declarations = {}
    cpp_declarations = {}
    go_modules = {}
    go_roots = {repo}
    for path in source_files:
        if path.suffix.casefold() == '.go':
            go_roots.update(parent for parent in path.parents if parent == repo or repo in parent.parents)
    for root in go_roots:
        go_mod_path = root / 'go.mod'
        try:
            data = read_bytes_or_none(go_mod_path)
        except OSError:
            data = None
        if data is not None:
            match = re.search(r'(?m)^\s*module\s+([^\s]+)', data.decode('utf-8', 'replace'))
            if match:
                go_modules[root] = match.group(1)
    for path in source_files:
        suffix = path.suffix.casefold()
        name = path.name.casefold()
        is_example_config = ((name.startswith('.env.') and name.endswith(('.example', '.sample', '.defaults', '.template')))
                             or name in {'env.example', 'example.env', 'sample.env', 'defaults.env'})
        if is_example_config:
            try:
                data = read_bytes_or_none(path)
            except OSError:
                data = None
            if data is not None:
                for match in _ENV_URL_CONFIG.finditer(data.decode('utf-8', 'replace')):
                    env_name, value = match.group(1), match.group(3)
                    if value.startswith('/') or re.match(r'^https?://', value, re.I):
                        environment_values.setdefault(env_name, set()).add(value)
            continue
        if suffix in {'.json', '.yaml', '.yml', '.toml', '.ini', '.properties', '.conf'}:
            try:
                data = read_bytes_or_none(path)
            except OSError:
                data = None
            if data is not None:
                for key, values in _structured_url_values(data.decode('utf-8', 'replace'), suffix).items():
                    structured_values.setdefault(key, set()).update(values)
            continue
        if suffix not in supported:
            continue
        rel = path.relative_to(repo).as_posix()
        try:
            data = read_bytes_or_none(path)
        except OSError:
            data = None
        if data is None:
            continue
        text = data.decode('utf-8', 'replace')
        contents[rel] = text
        values = {}
        duplicated = set()
        pattern = _PY_URL_CONSTANT if suffix == '.py' else _JS_URL_CONSTANT
        for match in pattern.finditer(text):
            name, value = match.group(1), match.group(3)
            if not (value.startswith('/') or re.match(r'^https?://', value, re.I) or '/' in value):
                continue
            if name in values:
                duplicated.add(name)
            values[name] = value
        for match in _URL_CONSTANT_LITERAL.finditer(text):
            name, value = match.group(1), match.group(3)
            if name not in values and (value.startswith('/') or re.match(r'^https?://', value, re.I) or '/' in value):
                values[name] = value
        for name in duplicated:
            values.pop(name, None)
        declarations[rel] = values
        package_match = re.search(r'(?m)^\s*(?:package|namespace)\s+([A-Za-z_][\w.]*)', text)
        package = package_match.group(1) if package_match else ''
        class_name = Path(rel).stem
        for constant_name, constant_value in values.items():
            if package:
                qualified_declarations[f'{package}.{class_name}.{constant_name}'] = constant_value
                qualified_declarations[f'{package}.{constant_name}'] = constant_value
        if suffix == '.rb':
            tree = Parser(_LANGUAGES['.rb'][1]).parse(data)
            scoped_values = {}

            def collect_ruby_constants(node, scopes=()):
                if node.type in {'module', 'class'}:
                    name_node = node.child_by_field_name('name')
                    body = node.child_by_field_name('body')
                    if name_node is not None and body is not None:
                        collect_ruby_constants(body, (*scopes, _text(name_node, data)))
                    return
                if node.type == 'assignment':
                    left, right = node.child_by_field_name('left'), node.child_by_field_name('right')
                    if left is not None and left.type == 'constant' and right is not None:
                        value = _literal(right, data)
                        if value and ('/' in value or value.startswith('/') or re.match(r'^https?://', value, re.I)):
                            qualified = '::'.join((*scopes, _text(left, data)))
                            scoped_values[qualified] = value
                for child in node.named_children:
                    collect_ruby_constants(child, scopes)

            try:
                collect_ruby_constants(tree.root_node)
            except RecursionError:  # a file nested past the walker's reach keeps the constants found so far
                record_unreadable(path, 'URL constant collection stopped at the nesting limit')
            ruby_declarations[rel] = scoped_values
        if suffix in {'.c', '.h', '.hh', '.hpp', '.hxx', '.cpp', '.cc', '.cxx'}:
            tree = Parser(_LANGUAGES[suffix][1]).parse(data)
            namespaces = []

            def collect_cpp_namespaces(node, scopes=()):
                if node.type == 'namespace_definition':
                    name_node = node.child_by_field_name('name')
                    body = node.child_by_field_name('body')
                    if name_node is not None and body is not None:
                        nested = (*scopes, _text(name_node, data).replace('::', '::'))
                        namespaces.append((body.start_byte, body.end_byte, nested))
                        collect_cpp_namespaces(body, nested)
                    return
                for child in node.named_children:
                    collect_cpp_namespaces(child, scopes)

            literal_matches = _URL_CONSTANT_LITERAL.finditer(text)
            try:
                collect_cpp_namespaces(tree.root_node)
            except RecursionError:
                record_unreadable(path, 'URL constant collection stopped at the nesting limit')
                # Partial namespace ranges would assign constants to the wrong scope.
                literal_matches = iter(())
            scoped_values = {}
            for match in literal_matches:
                constant_name, value = match.group(1), match.group(3)
                if not (value.startswith('/') or re.match(r'^https?://', value, re.I) or '/' in value):
                    continue
                byte_offset = len(text[:match.start()].encode('utf-8'))
                scopes = [scope for start, end, scope in namespaces if start <= byte_offset < end]
                if scopes:
                    namespace = max(scopes, key=len)
                    scoped_values['::'.join((*namespace, constant_name))] = value
            cpp_declarations[rel] = scoped_values

    assignments, literals = {}, {}
    for rel, text in contents.items():
        literal_spans = []
        for match in _URL_CONSTANT_LITERAL.finditer(text):
            name, value = match.group(1), match.group(3)
            if name != name.upper() or not (value.startswith('/') or re.match(r'^https?://', value, re.I) or '/' in value):
                continue
            assignments[name] = assignments.get(name, 0) + 1
            literal_spans.append(match.span())
            literals[name] = value
        for match in _URL_CONSTANT_ASSIGN.finditer(text):
            name = match.group(1)
            if name == name.upper() and not any(start <= match.start() < end for start, end in literal_spans):
                assignments[name] = assignments.get(name, 0) + 1
    unique_constants = {name: value for name, value in literals.items() if assignments.get(name) == 1}
    unique_constants['__ambiguous_config_keys__'] = {name for name, values in structured_values.items() if len(values) > 1}
    for name, values in structured_values.items():
        if name not in assignments and len(values) == 1:
            unique_constants[name] = next(iter(values))
    unique_environment = {'env:' + name: next(iter(values)) for name, values in environment_values.items() if len(values) == 1}

    # Resolve unique URL-named constants composed only of quoted literals and
    # known constants. Unknown identifiers, duplicates, and cycles stay out.
    expressions, local_assignment_counts = {}, {}
    for rel, text in contents.items():
        literal_starts = {match.start() for match in _URL_CONSTANT_LITERAL.finditer(text)}
        for match in _URL_CONSTANT_ASSIGN.finditer(text):
            name = match.group(1)
            if name == name.upper():
                local_assignment_counts.setdefault(rel, {})[name] = local_assignment_counts.setdefault(rel, {}).get(name, 0) + 1
            if name != name.upper() or match.start() in literal_starts:
                continue
            expression = text[match.end():].splitlines()[0].strip()
            if expression:
                expressions.setdefault(rel, {})[name] = expression
    for _ in range(min(32, sum(map(len, expressions.values())) + 1)):
        changed = False
        for rel, names in expressions.items():
            local_values = {**unique_constants, **declarations.get(rel, {})}
            for name, expression in names.items():
                if name in declarations.get(rel, {}) or local_assignment_counts.get(rel, {}).get(name) != 1:
                    continue
                value = _static_url_expression(expression, local_values)
                if value is None:
                    continue
                declarations.setdefault(rel, {})[name] = value
                local_values[name] = value
                if assignments.get(name) == 1:
                    unique_constants[name] = value
                package_match = re.search(r'(?m)^\s*(?:package|namespace)\s+([A-Za-z_][\w.]*)', contents[rel])
                if package_match:
                    package = package_match.group(1)
                    class_name = Path(rel).stem
                    qualified_declarations[f'{package}.{class_name}.{name}'] = value
                    qualified_declarations[f'{package}.{name}'] = value
                suffix = Path(rel).suffix.casefold()
                source_bytes = contents[rel].encode('utf-8')
                if suffix == '.rb':
                    tree = Parser(_LANGUAGES[suffix][1]).parse(source_bytes)

                    def add_ruby_constant(node, scopes=()):
                        if node.type in {'module', 'class'}:
                            name_node = node.child_by_field_name('name')
                            body = node.child_by_field_name('body')
                            if name_node is not None and body is not None:
                                add_ruby_constant(body, (*scopes, _text(name_node, source_bytes)))
                            return
                        if node.type == 'assignment':
                            left = node.child_by_field_name('left')
                            if left is not None and left.type == 'constant' and _text(left, source_bytes) == name:
                                ruby_declarations.setdefault(rel, {})['::'.join((*scopes, name))] = value
                        for child in node.named_children:
                            add_ruby_constant(child, scopes)

                    add_ruby_constant(tree.root_node)
                elif suffix in {'.c', '.h', '.hh', '.hpp', '.hxx', '.cpp', '.cc', '.cxx'}:
                    tree = Parser(_LANGUAGES[suffix][1]).parse(source_bytes)
                    namespace_ranges = []

                    def add_cpp_namespaces(node, scopes=()):
                        if node.type == 'namespace_definition':
                            name_node = node.child_by_field_name('name')
                            body = node.child_by_field_name('body')
                            if name_node is not None and body is not None:
                                nested = (*scopes, _text(name_node, source_bytes).replace('::', '::'))
                                namespace_ranges.append((body.start_byte, body.end_byte, nested))
                                add_cpp_namespaces(body, nested)
                            return
                        for child in node.named_children:
                            add_cpp_namespaces(child, scopes)

                    try:
                        add_cpp_namespaces(tree.root_node)
                    except RecursionError:
                        record_unreadable(repo / rel, 'URL constant collection stopped at the nesting limit')
                    else:
                        declaration = next((match for match in _URL_CONSTANT_ASSIGN.finditer(contents[rel])
                                            if match.group(1) == name), None)
                        if declaration is not None:
                            offset = len(contents[rel][:declaration.start()].encode('utf-8'))
                            scopes = [scope for start, end, scope in namespace_ranges if start <= offset < end]
                            if scopes:
                                namespace = max(scopes, key=len)
                                cpp_declarations.setdefault(rel, {})['::'.join((*namespace, name))] = value
                changed = True
        if not changed:
            break

    available = set(contents)
    result = {}
    go_package_constants = {}
    rust_module_constants = {}
    swift_module_constants = {}
    for rel, values in declarations.items():
        if Path(rel).suffix.casefold() == '.rs':
            module_path = Path(rel).with_suffix('')
            parts = list(module_path.parts)
            if parts and parts[0] == 'src':
                parts.pop(0)
            if parts and parts[-1] in {'lib', 'main', 'mod'}:
                parts.pop()
            rust_module = 'crate' + ('::' + '::'.join(parts) if parts else '')
            rust_module_constants[rust_module] = values
        if Path(rel).suffix.casefold() != '.go':
            if Path(rel).suffix.casefold() == '.swift':
                parts = Path(rel).parts
                if len(parts) >= 3 and parts[0] == 'Sources':
                    module = parts[1]
                    swift_module_constants.setdefault(module, []).append(values)
            continue
        abs_path = repo / rel
        roots = [root for root in go_modules if abs_path == root or root in abs_path.parents]
        if not roots:
            continue
        root = max(roots, key=lambda item: len(item.parts))
        package_path = go_modules[root]
        relative_dir = abs_path.parent.relative_to(root).as_posix()
        if relative_dir != '.':
            package_path = package_path.rstrip('/') + '/' + relative_dir
        package = re.search(r'(?m)^\s*package\s+([A-Za-z_]\w*)', contents.get(rel, ''))
        go_package_constants.setdefault(package_path, []).append((package.group(1) if package else None, values))
    js_suffixes = ('.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.mts', '.cts')
    for rel, text in contents.items():
        local_constants = {match.group(1) for match in _URL_CONSTANT_ASSIGN.finditer(text)}
        bindings = {name: value for name, value in unique_constants.items() if name not in local_constants}
        bindings.update(unique_environment)
        is_python = Path(rel).suffix.casefold() == '.py'
        imports = _PY_NAMED_IMPORT.finditer(text) if is_python else _JS_NAMED_IMPORT.finditer(text)
        for match in imports:
            if is_python:
                reference = match.group(1)
                leading_dots = len(reference) - len(reference.lstrip('.'))
                module = reference[leading_dots:]
                parent = Path(rel).parent
                for _ in range(max(0, leading_dots - 1)):
                    parent = parent.parent
                base = (parent / module.replace('.', '/')).as_posix() if leading_dots else module.replace('.', '/')
                candidates = [base + '.py', f'{base}/__init__.py']
                import_list = match.group(2).strip().strip('()')
            else:
                reference = match.group(3)
                if not reference.startswith('.'):
                    continue
                base = _relative_reference(rel, reference)
                candidates = [base] if Path(base).suffix else [base + ext for ext in js_suffixes] + [f'{base}/index{ext}' for ext in js_suffixes]
                import_list = match.group(1)
            target = next((candidate for candidate in candidates if candidate in available), None)
            if target is None:
                continue
            for item in import_list.split(','):
                imported = re.fullmatch(r'\s*([A-Za-z_$][\w$]*)(?:\s+(?:as|AS)\s+([A-Za-z_$][\w$]*))?\s*', item)
                if not imported:
                    continue
                original, alias = imported.group(1), imported.group(2) or imported.group(1)
                value = declarations.get(target, {}).get(original)
                if value is not None:
                    bindings[alias] = value
        if Path(rel).suffix.casefold() in {'.java', '.kt', '.kts'}:
            for match in re.finditer(
                    r'(?m)^\s*import\s+(static\s+)?([A-Za-z_][\w.]*)'
                    r'(?:\s+as\s+([A-Za-z_][\w]*))?\s*;?', text):
                is_static, qualified, alias = match.groups()
                value = qualified_declarations.get(qualified)
                if value is None and not is_static:
                    value = qualified_declarations.get(qualified)
                if value is not None:
                    bindings[alias or qualified.rsplit('.', 1)[-1]] = value
        if Path(rel).suffix.casefold() == '.cs':
            imported_types = []
            for match in re.finditer(r'(?m)^\s*using\s+(static\s+)?(?:(\w+)\s*=\s*)?([A-Za-z_][\w.]*)\s*;', text):
                is_static, alias, imported_path = match.groups()
                imported_types.append((imported_path, alias, bool(is_static)))
            candidates_by_name = {}
            for qualified, value in qualified_declarations.items():
                for imported_path, alias, is_static in imported_types:
                    if is_static or alias:
                        prefix = imported_path + '.'
                        if not qualified.startswith(prefix):
                            continue
                        suffix = qualified[len(prefix):]
                        if '.' in suffix:
                            continue
                        name = suffix
                        reference = f'{alias}.{name}' if alias else name
                    else:
                        prefix = imported_path + '.'
                        if not qualified.startswith(prefix):
                            continue
                        suffix = qualified[len(prefix):].split('.')
                        if len(suffix) != 2:
                            continue
                        reference = f'{suffix[0]}.{suffix[1]}'
                    candidates_by_name.setdefault(reference, set()).add(value)
            for reference, values in candidates_by_name.items():
                if len(values) == 1 and reference.split('.')[-1] not in local_constants:
                    bindings[reference] = next(iter(values))
        if Path(rel).suffix.casefold() == '.php':
            imported_values = {}
            for match in re.finditer(r'(?m)^\s*use\s+(const\s+)?([A-Za-z_\\][\w\\]*)(?:\s+as\s+(\w+))?\s*;', text):
                is_const, imported_path, alias = match.groups()
                normalized = imported_path.strip('\\').replace('\\', '.')
                if is_const:
                    value = qualified_declarations.get(normalized)
                    name = alias or imported_path.rsplit('\\', 1)[-1]
                    if value is not None:
                        imported_values.setdefault(name, set()).add(value)
                else:
                    class_alias = alias or imported_path.rsplit('\\', 1)[-1]
                    for qualified, value in qualified_declarations.items():
                        if qualified.startswith(normalized + '.'):
                            name = qualified[len(normalized) + 1:]
                            if '.' not in name:
                                imported_values.setdefault(f'{class_alias}::{name}', set()).add(value)
            for reference, values in imported_values.items():
                if len(values) == 1 and reference.split('::')[-1] not in local_constants:
                    bindings[reference] = next(iter(values))
        if Path(rel).suffix.casefold() == '.rb':
            for match in re.finditer(r'''(?m)^\s*require_relative\s*\(?\s*['"]([^'"]+)['"]\s*\)?''', text):
                base = _relative_reference(rel, match.group(1))
                candidates = [base] if Path(base).suffix else [base + '.rb']
                target = next((candidate for candidate in candidates if candidate in ruby_declarations), None)
                if target is not None:
                    bindings.update(ruby_declarations[target])
        if Path(rel).suffix.casefold() in {'.c', '.h', '.hh', '.hpp', '.hxx', '.cpp', '.cc', '.cxx'}:
            for match in re.finditer(r'(?m)^\s*#\s*include\s*\"([^\"]+)\"', text):
                include = match.group(1)
                base = _relative_reference(rel, include)
                target = base if base in cpp_declarations else None
                if target is None:
                    suffix_matches = [candidate for candidate in cpp_declarations
                                      if candidate.endswith('/' + include) or candidate == include]
                    if len(suffix_matches) == 1:
                        target = suffix_matches[0]
                if target is not None:
                    bindings.update(cpp_declarations[target])
        if Path(rel).suffix.casefold() == '.rs':
            for match in re.finditer(r'(?m)^\s*(?:pub\s+)?use\s+([\w:]+)(?:\s+as\s+(\w+))?\s*;', text):
                qualified, alias = match.groups()
                module_path, separator, constant_name = qualified.rpartition('::')
                value = rust_module_constants.get(module_path, {}).get(constant_name) if separator else None
                if value is not None:
                    bindings[alias or constant_name] = value
        if Path(rel).suffix.casefold() == '.swift':
            imported_modules = set(re.findall(r'(?m)^\s*(?:@testable\s+)?import\s+([A-Za-z_]\w*)', text))
            values_by_name = {}
            for module in imported_modules:
                module_values = swift_module_constants.get(module, [])
                names = set.union(*(set(values) for values in module_values)) if module_values else set()
                for name in names:
                    candidates = {value[name] for value in module_values if name in value}
                    if len(candidates) == 1:
                        value = next(iter(candidates))
                        bindings[f'{module}.{name}'] = value
                        values_by_name.setdefault(name, set()).add(value)
            for name, values in values_by_name.items():
                if len(values) == 1 and name not in local_constants:
                    bindings[name] = next(iter(values))
        result[rel] = bindings
        if Path(rel).suffix.casefold() == '.go':
            go_imports = {}
            for match in re.finditer(r'''(?m)^\s*(?:(\w+)\s+)?["']([^"']+)["']''', text):
                import_path = match.group(2)
                package_alias = match.group(1) or import_path.rsplit('/', 1)[-1]
                go_imports[package_alias] = import_path
            local_go_constants = {}
            for alias, import_path in go_imports.items():
                package_values = [values for _, values in go_package_constants.get(import_path, [])]
                # A constant is usable when every file that declares it agrees on its value; declaring it in only one file of the package is normal.
                names = set().union(*(set(values) for values in package_values)) if package_values else set()
                for name in names:
                    values = {value[name] for value in package_values if name in value}
                    if len(values) == 1:
                        local_go_constants[f'{alias}.{name}'] = next(iter(values))
            result[rel].update(local_go_constants)
    return result


def _normalise_url(value, inferred=False):
    """Return a privacy-safe route candidate and its uncertainty, or a reason."""
    if value is None:
        return {'reason': 'dynamic or unsupported URL'}
    note = None
    if value.startswith('{base}'):
        value, _fragment_marker, _fragment = value.partition('#')
        value, _query_marker, query = value.partition('?')
        query_suffix = _safe_query_suffix(query)
        value = value[len('{base}'):]
        # A bare unknown base + id offers no useful routing evidence.
        if sum(bool(p) and p != '{param}' for p in value.split('/')) < 2:
            return {'reason': 'dynamic or unsupported URL'}
        inferred, note = True, 'dynamic URL prefix not resolved; path is a possible suffix'
    elif value.startswith('//') or re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:', value):
        try:
            parsed = urlsplit(value)
        except ValueError:
            return {'reason': 'dynamic or unsupported URL'}
        if (parsed.scheme and parsed.scheme.lower() not in {'http', 'https'}) or not parsed.netloc:
            return {'reason': 'URL is not root-relative'}
        value = parsed.path or '/'
        query_suffix = _safe_query_suffix(parsed.query)
        inferred, note = True, 'absolute URL origin not verified'
    else:
        value, _fragment_marker, _fragment = value.partition('#')
        value, _query, query = value.partition('?')
        query_suffix = _safe_query_suffix(query)
    if not value.startswith('/') or value.startswith('//'):
        return {'reason': 'URL is not root-relative'}
    # The partial-interpolation check reads the path only: a query suffix after a whole `{param}` segment is not a
    # partly interpolated segment.
    partial_segment = any('{param}' in segment and segment != '{param}' for segment in value.split('/'))
    value += query_suffix
    if partial_segment:
        inferred = True
        note = '; '.join(filter(None, (note, 'partially interpolated URL segment may differ at runtime')))
    return {'path': value, 'confidence': 'inferred' if inferred else 'matched',
            'note': note or ('URL uses a locally resolved value that may differ at runtime' if inferred else None)}


def _safe_query_suffix(query: str) -> str:
    """Retain query parameter names while redacting values from evidence."""
    if not query:
        return ''
    try:
        values = parse_qsl(query, keep_blank_values=True, strict_parsing=False)
    except ValueError:
        return '?{query}'
    if not values:
        return '?{query}'
    return '?' + '&'.join(f'{quote_plus(key)}={{value}}' for key, _value in values)


def _method_option(node, source):
    if node is None:
        return 'GET'
    if node.type != 'object':
        return None
    method = 'GET'
    for item in node.named_children:
        # Spread/computed properties can overwrite the method at runtime.
        if item.type == 'shorthand_property_identifier':
            if _text(item, source) == 'method':
                return None
            continue
        if item.type != 'pair':
            return None
        key = item.child_by_field_name('key')
        value = item.child_by_field_name('value')
        key_text = _text(key, source).strip("'\"")
        if not key or key.type not in {'property_identifier', 'string'}:
            return None
        if key_text == 'method':
            literal = _literal(value, source)
            method = literal.upper() if literal else None
            if method not in _METHODS:
                return None
    return method


def _object_value(node, source, name):
    if node is None or node.type != 'object':
        return None
    for child in node.named_children:
        if child.type == 'pair':
            key = child.child_by_field_name('key')
            if _text(key, source).strip("'\"") == name:
                return child.child_by_field_name('value')
    return None


def _unwrap(node):
    while node is not None and node.type == 'parenthesized_expression' and len(node.named_children) == 1:
        node = node.named_children[0]
    return node


def _rtk_base(node, source):
    """A literal fetchBaseQuery baseUrl in the enclosing createApi call, if visible."""
    current = node.parent
    hops = 0
    while current and hops < _MAX_UP:
        hops += 1
        if current.type == 'call_expression' and _text(current.child_by_field_name('function'), source) == 'createApi':
            args = current.child_by_field_name('arguments')
            config = args.named_children[0] if args and args.named_children else None
            base_query = _object_value(config, source, 'baseQuery')
            if base_query and base_query.type == 'call_expression' and _text(base_query.child_by_field_name('function'), source) == 'fetchBaseQuery':
                base_args = base_query.child_by_field_name('arguments')
                opts = base_args.named_children[0] if base_args and base_args.named_children else None
                value = _object_value(opts, source, 'baseUrl')
                return _literal(value, source) if value else ''
            return None
        current = current.parent
    return None


def _rtk_builder(node, source, function):
    match = re.fullmatch(r'([A-Za-z_$][\w$]*)\.(query|mutation)', function)
    if not match:
        return False
    if match.group(1) == 'builder':
        return True
    parent = node.parent
    hops = 0
    while parent is not None and hops < _MAX_UP:
        hops += 1
        if parent.type == 'pair' and _text(parent.child_by_field_name('key'), source).strip("'\"") == 'endpoints':
            callback = parent.child_by_field_name('value')
            if callback is None or callback.type != 'arrow_function':
                return False
            param = callback.child_by_field_name('parameter')
            if param is not None:
                return _text(param, source) == match.group(1)
            params = callback.child_by_field_name('parameters')
            names = []
            for item in params.named_children if params else ():
                pattern = item.child_by_field_name('pattern')
                if pattern is not None:
                    names.append(_text(pattern, source))
                elif item.type == 'identifier':
                    names.append(_text(item, source))
            return len(names) == 1 and names[0] == match.group(1)
        parent = parent.parent
    return False


def _rtk_request(node, source):
    """Redux endpoint query callback: string/template or {url, method}."""
    function = _text(node.child_by_field_name('function'), source)
    if not _rtk_builder(node, source, function):
        return None
    args = node.child_by_field_name('arguments')
    options = args.named_children[0] if args and args.named_children else None
    callback = _object_value(options, source, 'query')
    if callback is None or callback.type != 'arrow_function':
        return {'reason': 'dynamic or unsupported URL'}
    body = _unwrap(callback.child_by_field_name('body'))
    if body is not None and body.type == 'object':
        method = _method_option(body, source)
        url = _literal(_object_value(body, source, 'url'), source)
    else:
        method, url = 'GET', _literal(body, source)
    if method not in _METHODS:
        return {'reason': 'dynamic or unsupported method'}
    if url is None:
        return {'reason': 'dynamic or unsupported URL'}
    base = _rtk_base(node, source)
    # An unknown base may add a path prefix; keep this as an inferred
    # candidate rather than asserting the final request path.
    inferred = base is None
    if base is None:
        base = ''
    if '?' in base or '#' in base:
        return {'reason': 'dynamic or unsupported URL'}
    # An absolute endpoint overrides a base; otherwise preserve an absolute
    # base until normalization so the unverified origin is not lost.
    absolute = url.startswith('//') or re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:', url)
    if absolute:
        value = url
    elif base.startswith('//') or re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:', base):
        value = base.rstrip('/') + '/' + url.lstrip('/')
    else:
        value = '/' + '/'.join(part.strip('/') for part in (base, url) if part.strip('/'))
    location = _normalise_url(value, inferred)
    if 'reason' in location:
        return location
    if inferred and location.get('note') != 'absolute URL origin not verified':
        location['note'] = 'request base URL is not statically resolved'
    return {'method': method, 'client': function, **location}


def _wretch_rooted(expression, source, client_names):
    if expression is None or expression.type != 'call_expression':
        return False
    function = expression.child_by_field_name('function')
    if function is None:
        return False
    if function.type == 'identifier':
        return _text(function, source) in client_names
    if function.type == 'member_expression':
        prop = function.child_by_field_name('property')
        return bool(prop and _text(prop, source) == 'url' and
                    _wretch_rooted(function.child_by_field_name('object'), source, client_names))
    return False


def _wretch_base(expression, source, client_names, external_constants=None):
    """Resolve a direct Wretch factory or URL builder to its static target."""
    if expression is None or expression.type != 'call_expression':
        return False, None
    function = expression.child_by_field_name('function')
    arguments = expression.child_by_field_name('arguments')
    values = arguments.named_children if arguments else []
    if function and function.type == 'identifier' and _text(function, source) in client_names:
        if not values:
            return True, None
        return True, _resolve_url(values[0], source, {}, constants=external_constants)[0]
    if function and function.type == 'member_expression':
        prop = function.child_by_field_name('property')
        if (prop and _text(prop, source) == 'url' and
                _wretch_rooted(function.child_by_field_name('object'), source, client_names)):
            if not values:
                return True, None
            return True, _resolve_url(values[0], source, {}, constants=external_constants)[0]
    return False, None


def _wretch_request(node, source, bindings, external_constants=None):
    """Extract Wretch's fluent request call from a statically known URL chain."""
    function = node.child_by_field_name('function')
    if function is None or function.type != 'member_expression':
        return None
    prop = function.child_by_field_name('property')
    method_name = _text(prop, source).lower() if prop else ''
    if method_name not in {'get', 'post', 'put', 'patch', 'delete', 'head', 'options'}:
        return None
    receiver = function.child_by_field_name('object')
    instances = (bindings or {}).get('__wretch_instances__', {})
    clients = (bindings or {}).get('__wretch_clients__', set())
    if receiver and receiver.type == 'identifier' and _text(receiver, source) in instances:
        raw = instances[_text(receiver, source)]
    else:
        recognized, raw = _wretch_base(receiver, source, clients, external_constants)
        if not recognized:
            return None
    if raw is None:
        return {'reason': 'dynamic or unsupported URL'}
    location = _normalise_url(raw, True)
    if 'reason' in location:
        return location
    return {'method': method_name.upper(), 'client': 'wretch.' + method_name, **location}


def _client_bindings(root, source, external_constants=None):
    """Resolve common HTTP client imports and statically configured instances."""
    fetch_modules = {'node-fetch', 'cross-fetch', 'isomorphic-fetch', 'undici'}
    supported = {'axios', 'got', 'ky', 'ofetch', 'superagent', 'undici', 'wretch', *fetch_modules}
    imports = {module: ({module} if module == 'axios' else set()) for module in supported}
    undici_requests = set()
    ofetch_clients = set()
    wretch_clients = set()
    wretch_instances = {}
    fetch_clients = set()
    nodes = [root]
    declarations, object_configs = [], {}
    while nodes:
        node = nodes.pop()
        nodes.extend(node.named_children)
        if node.type == 'import_statement':
            module = node.child_by_field_name('source')
            imported_module = _literal(module, source)
            if imported_module in supported:
                clause = next((c for c in node.named_children if c.type == 'import_clause'), None)
                if clause:
                    for child in clause.named_children:
                        aliases = [child] if child.type == 'identifier' else child.named_children if child.type == 'namespace_import' else []
                        if aliases and aliases[-1].type == 'identifier':
                            imported_name = _text(aliases[-1], source)
                            imports[imported_module].add(imported_name)
                            if imported_module == 'wretch':
                                wretch_clients.add(imported_name)
                        elif imported_module == 'wretch':
                            wretch_clients.update(_text(alias, source) for alias in aliases[-1:])
                        elif imported_module == 'ofetch' and child.type == 'named_imports':
                            for specifier in child.named_children:
                                if specifier.type != 'import_specifier' or _text(specifier.child_by_field_name('name'), source) not in {'ofetch', '$fetch'}:
                                    continue
                                alias = specifier.child_by_field_name('alias')
                                imports['ofetch'].add(_text(alias, source) if alias else _text(specifier.child_by_field_name('name'), source))
                        elif imported_module in fetch_modules and child.type == 'named_imports':
                            for specifier in child.named_children:
                                if specifier.type != 'import_specifier':
                                    continue
                                original = _text(specifier.child_by_field_name('name'), source)
                                alias = specifier.child_by_field_name('alias')
                                imported_name = _text(alias, source) if alias else original
                                if original == 'fetch':
                                    fetch_clients.add(imported_name)
                                elif imported_module == 'undici' and original == 'request':
                                    undici_requests.add(imported_name)
                        elif imported_module == 'undici' and child.type == 'named_imports':
                            for specifier in child.named_children:
                                if specifier.type != 'import_specifier' or _text(specifier.child_by_field_name('name'), source) != 'request':
                                    continue
                                alias = specifier.child_by_field_name('alias')
                                undici_requests.add(_text(alias, source) if alias else 'request')
        elif node.type == 'variable_declarator':
            declarations.append(node)
            name, value = node.child_by_field_name('name'), node.child_by_field_name('value')
            if name and name.type == 'identifier' and value and value.type == 'object':
                object_configs.setdefault(_text(name, source), []).append(value)
            if name and name.type == 'identifier' and value and value.type == 'call_expression':
                if _text(value.child_by_field_name('function'), source) == 'require':
                    args = value.child_by_field_name('arguments')
                    values = args.named_children if args else []
                    required = _literal(values[0], source) if values else None
                    if required in supported:
                        imports[required].add(_text(name, source))
                        if required == 'wretch':
                            wretch_clients.add(_text(name, source))
                        if required == 'undici':
                            undici_requests.add(_text(name, source) + '.request')
    clients = {name: '' for names in imports.values() for name in names}
    undici_requests.update(name + '.request' for name in imports['undici'])
    for node in declarations:
        name, value = node.child_by_field_name('name'), node.child_by_field_name('value')
        if not name or name.type != 'identifier' or value is None or value.type != 'call_expression':
            continue
        instance, base = _wretch_base(value, source, wretch_clients, external_constants)
        if instance:
            wretch_instances[_text(name, source)] = base
        func = _text(value.child_by_field_name('function'), source)
        factory = next(((module, alias) for module in ('axios', 'ky', 'got', 'ofetch', 'superagent')
                        for alias in imports[module]
                        if func == alias + ('.extend' if module == 'got' else '.agent' if module == 'superagent' else '.create')), None)
        if factory is None:
            continue
        module, _alias = factory
        args = value.child_by_field_name('arguments')
        if module == 'superagent':
            clients[_text(name, source)] = '' if not args or not args.named_children else None
            continue
        config = args.named_children[0] if args and args.named_children else None
        if config is not None and config.type == 'identifier':
            candidates = object_configs.get(_text(config, source), [])
            config = candidates[0] if len(candidates) == 1 else None
        if config is None:
            base = '' if not args or not args.named_children else None
        elif config.type != 'object':
            base = None
        else:
            # Computed keys or spreads can overwrite the configured prefix at runtime.
            pairs = [child for child in config.named_children if child.type == 'pair']
            key = 'prefixUrl' if module in {'ky', 'got'} else 'baseURL'
            fields = [child for child in pairs if _text(child.child_by_field_name('key'), source).strip("'\"") == key]
            if len(pairs) != len(config.named_children) or len(fields) > 1:
                base = None
            else:
                field = _object_value(config, source, key)
                base = _resolve_url(field, source, {}, constants=external_constants)[0] if field else ''
        client_name = _text(name, source)
        clients[client_name] = base
        if module == 'ofetch':
            ofetch_clients.add(client_name)
    ofetch_clients.update(imports['ofetch'])
    fetch_clients.update(name for module in fetch_modules for name in imports[module])
    clients['__undici_requests__'] = undici_requests
    clients['__wretch_clients__'] = wretch_clients
    clients['__wretch_instances__'] = wretch_instances
    clients['__ofetch_clients__'] = ofetch_clients
    clients['__fetch_clients__'] = fetch_clients
    return clients


def _js_wrappers(root, source, external_constants=None):
    """Recognize local object methods forwarding one parameter to an HTTP client.

    This deliberately covers only a literal, single-assignment prefix and a
    direct template concatenation; more complex wrappers remain unresolved.
    """
    declarations, constants, conflicts, stack = [], dict(external_constants or {}), set(), [root]
    while stack:
        node = stack.pop()
        stack.extend(node.named_children)
        if node.type != 'variable_declarator':
            continue
        name, value = node.child_by_field_name('name'), node.child_by_field_name('value')
        if not name or name.type != 'identifier' or value is None:
            continue
        key = _text(name, source)
        if value.type == 'object':
            declarations.append((key, value))
        parent = node.parent
        if parent is not None and parent.type == 'lexical_declaration' and _text(parent, source).lstrip().startswith('const '):
            literal = _literal(value, source)
            if literal is not None:
                if key in constants:
                    conflicts.add(key)
                constants[key] = literal
    for name in conflicts:
        constants.pop(name, None)
    wrappers, duplicates, suppressed, wrapper_sites = {}, set(), set(), {}
    for object_name, obj in declarations:
        for pair in obj.named_children:
            if pair.type != 'pair':
                continue
            key, callback = pair.child_by_field_name('key'), pair.child_by_field_name('value')
            if not key or callback is None or callback.type != 'arrow_function':
                continue
            method_name = _text(key, source).strip("'\"")
            param = callback.child_by_field_name('parameter')
            if param is None:
                params = callback.child_by_field_name('parameters')
                first = params.named_children[0] if params and params.named_children else None
                param = first if first and first.type == 'identifier' else first.child_by_field_name('pattern') if first else None
            param_name = _text(param, source)
            if not re.fullmatch(r'[A-Za-z_$][\w$]*', param_name):
                continue
            candidates, pending = [], [callback.child_by_field_name('body')]
            while pending:
                node = pending.pop()
                if node is None:
                    continue
                pending.extend(node.named_children)
                if node.type != 'call_expression':
                    continue
                function = _text(node.child_by_field_name('function'), source)
                match = re.fullmatch(r'(?:superagent|axios)\.(get|post|put|patch|delete|del|head|options)', function)
                if not match:
                    continue
                args = node.child_by_field_name('arguments')
                target = args.named_children[0] if args and args.named_children else None
                if target is None or target.type != 'template_string':
                    continue
                parts = target.named_children
                if len(parts) != 2 or any(part.type != 'template_substitution' for part in parts):
                    continue
                names = [_text(part.named_children[0], source) if part.named_children else '' for part in parts]
                if names[1] != param_name or names[0] not in constants:
                    continue
                method = match.group(1).upper()
                candidates.append((('DELETE' if method == 'DEL' else method, constants[names[0]]), node.start_byte))
            if len(candidates) != 1:
                continue
            full_name = object_name + '.' + method_name
            if full_name in duplicates:
                continue
            if full_name in wrappers:
                duplicates.add(full_name)
                suppressed.discard(wrapper_sites.pop(full_name))
                continue
            wrappers[full_name] = candidates[0][0]
            suppressed.add(candidates[0][1])
            wrapper_sites[full_name] = candidates[0][1]
    for name in duplicates:
        wrappers.pop(name, None)
    wrappers['__suppressed_calls__'] = suppressed
    return wrappers


def _python_clients(root, source, external_constants=None):
    modules = {'requests': '', 'httpx': '', 'aiohttp': '', 'urllib3': '', 'tornado.httpclient': 'tornado'}
    pending, clients, tornado_clients, httpx_client_types = [], {}, set(), set()
    has_direct_import = False
    scoped_clients, scopes = {}, {}
    annotated_httpx_types, imported_constructors = set(), {}
    request_aliases, urlopen_aliases, urllib_requests = set(), set(), {}
    scan = [root]
    while scan:
        current = scan.pop()
        scan.extend(current.named_children)
        if current.type == 'import_from_statement' and _text(current.child_by_field_name('module_name'), source) == 'urllib.request':
            for item in current.named_children:
                if item.type == 'aliased_import':
                    original, alias = item.child_by_field_name('name'), item.child_by_field_name('alias')
                    if original and _text(original, source) == 'Request':
                        request_aliases.add(_text(alias, source) if alias else 'Request')
                    if original and _text(original, source) == 'urlopen':
                        urlopen_aliases.add(_text(alias, source) if alias else 'urlopen')
                elif item.type == 'dotted_name' and _text(item, source) == 'Request':
                    request_aliases.add('Request')
                elif item.type == 'dotted_name' and _text(item, source) == 'urlopen':
                    urlopen_aliases.add('urlopen')
        elif current.type == 'import_statement':
            for item in current.named_children:
                if item.type == 'aliased_import':
                    original, alias = item.child_by_field_name('name'), item.child_by_field_name('alias')
                    if original and alias and _text(original, source) == 'urllib.request':
                        request_aliases.add(_text(alias, source) + '.Request')
                        urlopen_aliases.add(_text(alias, source) + '.urlopen')
                elif item.type == 'dotted_name' and _text(item, source) == 'urllib.request':
                    request_aliases.add('urllib.request.Request')
                    urlopen_aliases.add('urllib.request.urlopen')
    stack = [root]
    while stack:
        node = stack.pop()
        stack.extend(node.named_children)
        if node.type == 'import_statement':
            for part in node.named_children:
                if part.type == 'aliased_import':
                    original, alias = part.child_by_field_name('name'), part.child_by_field_name('alias')
                    if original and alias and _text(original, source) in {'requests', 'httpx', 'aiohttp', 'urllib3', 'tornado.httpclient'}:
                        modules[_text(alias, source)] = 'tornado' if _text(original, source) == 'tornado.httpclient' else ''
                        if _text(original, source) == 'httpx':
                            prefix = _text(alias, source)
                            httpx_client_types.update({prefix + '.AsyncClient', prefix + '.Client'})
                    elif original and alias and _text(original, source) == 'urllib.request':
                        request_aliases.add(_text(alias, source) + '.Request')
                        urlopen_aliases.add(_text(alias, source) + '.urlopen')
                elif part.type == 'dotted_name' and _text(part, source) == 'urllib.request':
                    request_aliases.add('urllib.request.Request')
                    urlopen_aliases.add('urllib.request.urlopen')
                elif part.type == 'dotted_name' and _text(part, source) == 'urllib3':
                    modules['urllib3'] = ''
                elif part.type == 'dotted_name' and _text(part, source) == 'httpx':
                    httpx_client_types.update({'httpx.AsyncClient', 'httpx.Client'})
        elif node.type == 'import_from_statement' and _text(node.child_by_field_name('module_name'), source) == 'tornado.httpclient':
            for item in node.named_children:
                if item.type == 'aliased_import':
                    original, alias = item.child_by_field_name('name'), item.child_by_field_name('alias')
                    if original and _text(original, source) in {'AsyncHTTPClient', 'HTTPClient'}:
                        modules[_text(alias, source) if alias else _text(original, source)] = 'tornado'
                elif item.type == 'dotted_name' and _text(item, source) in {'AsyncHTTPClient', 'HTTPClient'}:
                    modules[_text(item, source)] = 'tornado'
        elif node.type == 'import_from_statement' and _text(node.child_by_field_name('module_name'), source) in CONSTRUCTORS:
            has_direct_import = True
            library = _text(node.child_by_field_name('module_name'), source)
            for item in node.named_children[1:]:
                original = item.child_by_field_name('name') if item.type == 'aliased_import' else item
                alias = item.child_by_field_name('alias') if item.type == 'aliased_import' else None
                if original is not None and _text(original, source) in CONSTRUCTORS[library]:
                    imported_constructors[_text(alias or original, source)] = (library, _text(original, source))
            if _text(node.child_by_field_name('module_name'), source) == 'httpx':
                for item in node.named_children[1:]:
                    original = item.child_by_field_name('name') if item.type == 'aliased_import' else item
                    alias = item.child_by_field_name('alias') if item.type == 'aliased_import' else None
                    if original is not None and _text(original, source) in {'AsyncClient', 'Client'}:
                        annotated_httpx_types.add(_text(alias or original, source))
        elif node.type == 'import_from_statement' and _text(node.child_by_field_name('module_name'), source) == 'urllib.request':
            for item in node.named_children:
                if item.type == 'aliased_import':
                    original, alias = item.child_by_field_name('name'), item.child_by_field_name('alias')
                    if original and _text(original, source) == 'Request':
                        request_aliases.add(_text(alias, source) if alias else 'Request')
                    if original and _text(original, source) == 'urlopen':
                        urlopen_aliases.add(_text(alias, source) if alias else 'urlopen')
                elif item.type == 'dotted_name':
                    if _text(item, source) == 'Request':
                        request_aliases.add('Request')
                    elif _text(item, source) == 'urlopen':
                        urlopen_aliases.add('urlopen')
        elif node.type == 'import_from_statement' and _text(node.child_by_field_name('module_name'), source) == 'urllib3':
            for item in node.named_children:
                if item.type == 'aliased_import':
                    original, alias = item.child_by_field_name('name'), item.child_by_field_name('alias')
                    if original and _text(original, source) in {'PoolManager', 'ProxyManager'}:
                        modules[_text(alias, source) if alias else _text(original, source)] = ''
                elif item.type == 'dotted_name' and _text(item, source) in {'PoolManager', 'ProxyManager'}:
                    modules[_text(item, source)] = ''
        elif node.type == 'assignment':
            left, right = node.child_by_field_name('left'), node.child_by_field_name('right')
            if left and left.type == 'identifier' and right and right.type == 'call' and _text(right.child_by_field_name('function'), source) in request_aliases:
                args = right.child_by_field_name('arguments')
                values = args.named_children if args else []
                raw_method, url_node = 'GET', values[0] if values else None
                for value in values:
                    if value.type == 'keyword_argument' and _text(value.child_by_field_name('name'), source) == 'method':
                        raw_method = _literal(value.child_by_field_name('value'), source)
                urllib_requests[_text(left, source)] = {'method': raw_method.upper() if raw_method else None, 'url': url_node}
            if left and left.type == 'identifier' and right and right.type == 'call':
                pending.append((_text(left, source), right))
        elif node.type == 'as_pattern':
            alias = node.child_by_field_name('alias')
            call = next((child for child in node.named_children if child.type == 'call'), None)
            if alias and call:
                target = next((n for n in alias.named_children if n.type == 'identifier'), None)
                if target:
                    pending.append((_text(target, source), call))
    direct_imports = direct_http_imports(source) if has_direct_import else {}
    import_scopes = {}
    if root.has_error:
        httpx_client_types |= annotated_httpx_types
    for name, call in pending:
        func = _text(call.child_by_field_name('function'), source)
        receiver, _, constructor = func.rpartition('.')
        direct_tornado_constructor = not receiver and modules.get(func) == 'tornado' and func in {'AsyncHTTPClient', 'HTTPClient', 'Client'}
        if direct_tornado_constructor:
            receiver, constructor = func, func
        direct_urllib3_constructor = not receiver and func in {'PoolManager', 'ProxyManager'} and func in modules
        if direct_urllib3_constructor:
            receiver, constructor = func, func
        function_node = call.child_by_field_name('function')
        imported = direct_imports.get(tuple(function_node.start_point)) if function_node and function_node.type == 'identifier' else None
        if (imported is None and root.has_error
                and function_node and function_node.type == 'identifier'
                and func in imported_constructors):
            imported = fallback_constructor(function_node, func, scopes, import_scopes)  # the file did not parse: resolve nearest scope
        direct_constructor = imported is not None and imported[1] in CONSTRUCTORS[imported[0]]
        if direct_constructor:
            constructor = imported[1]
        if ((receiver not in modules and not direct_constructor)
                or constructor not in {'Session', 'session', 'Client', 'AsyncClient', 'ClientSession', 'PoolManager', 'ProxyManager'}
                and not (modules.get(receiver) == 'tornado' and constructor in {'AsyncHTTPClient', 'HTTPClient', 'Client'})):
            continue
        args = call.child_by_field_name('arguments')
        base, seen = '', False
        values = [v for v in args.named_children if v.type != 'comment'] if args else []
        if (constructor == 'ClientSession' and values
                and values[0].type not in {'keyword_argument', 'dictionary_splat', 'list_splat'}):
            base, seen = _resolve_url(values[0], source, {}, constants=external_constants)[0], True
        for item in values:
            if item.type in {'dictionary_splat', 'list_splat'}:
                base = None
                break
            if item.type == 'keyword_argument' and _text(item.child_by_field_name('name'), source) == 'base_url':
                if seen:
                    base = None
                    break
                seen = True
                base = _resolve_url(item.child_by_field_name('value'), source, {},
                                    constants=external_constants)[0]
        clients[name] = base
        scoped_clients[binding_scope(call, name, scopes), name] = (base, constructor == 'ClientSession')
        if direct_tornado_constructor or modules.get(receiver) == 'tornado':
            tornado_clients.add(name)
    return {**modules, **clients, '__tornado_clients__': tornado_clients,
            '__urllib_request_aliases__': request_aliases, '__urllib_urlopen_aliases__': urlopen_aliases,
            '__urllib_requests__': urllib_requests, '__httpx_client_types__': httpx_client_types,
            '__direct_http_imports__': direct_imports, '__scoped_clients__': scoped_clients, '__scopes__': scopes}


def _python_httpx_typed_parameter(node, source, bindings, receiver):
    """Return whether `receiver` is an explicitly HTTPX-typed parameter."""
    function = node
    hops = 0
    while function is not None and function.type != 'function_definition' and hops < _MAX_UP:
        function = function.parent
        hops += 1
    if function is None or function.type != 'function_definition':
        return False
    parameters = function.child_by_field_name('parameters')
    client_types = (bindings or {}).get('__httpx_client_types__', set())
    for parameter in parameters.named_children if parameters else ():
        if parameter.type not in {'typed_parameter', 'typed_default_parameter'}:
            continue
        name = next((child for child in parameter.named_children if child.type == 'identifier'), None)
        annotation = parameter.child_by_field_name('type')
        if name is None or annotation is None or _text(name, source) != receiver:
            continue
        annotation_text = _text(annotation, source)
        direct_imports = (bindings or {}).get('__direct_http_imports__', {})
        if any(direct_imports.get(tuple(part.start_point)) in {('httpx', 'Client'), ('httpx', 'AsyncClient')}
               for part in _walk_nodes(annotation) if part.type in {'identifier', 'string'}):
            return True
        if any(re.search(r'(?<![\w])' + re.escape(client_type) + r'(?![\w])', annotation_text)
               for client_type in client_types):
            return True
    return False


_GO_FMT_DIRECTIVE = re.compile(r'%(?:\[[1-9]\d*\])?[#0\- +]*(?:\d+|\*)?(?:\.(?:\d+|\*))?(?:\[[1-9]\d*\])?[bcdeEfFgGosuxXvqpwtT]')


def _go_format_path(format_string):
    """Replace Go fmt verbs with path parameters; reject malformed directives."""
    parts, index, dynamic = [], 0, False
    while index < len(format_string):
        if format_string[index] != '%':
            parts.append(format_string[index])
            index += 1
            continue
        if format_string.startswith('%%', index):
            parts.append('%')
            index += 2
            continue
        match = _GO_FMT_DIRECTIVE.match(format_string, index)
        if match is None:
            return None
        parts.append('{param}')
        dynamic = True
        index = match.end()
    return ''.join(parts), dynamic


def _go_table_request_candidates(call, root, source):
    """Expand a Go NewRequest call over literal rows in its local table-driven range."""
    arguments = call.child_by_field_name('arguments')
    args = arguments.named_children if arguments else []
    if len(args) < 2:
        return []

    def field_reference(node):
        if node is None or node.type != 'selector_expression':
            return None, None
        receiver, field = node.child_by_field_name('operand'), node.child_by_field_name('field')
        if receiver is None or field is None or receiver.type != 'identifier':
            return None, None
        return _text(receiver, source), _text(field, source)

    row_variable, method_field = field_reference(args[0])
    url_variable, url_field = field_reference(args[1])
    if not row_variable or row_variable != url_variable:
        return []

    table_name = None
    parent = call.parent
    hops = 0
    while parent is not None and hops < _MAX_UP:
        hops += 1
        if parent.type == 'for_statement':
            clause = next((child for child in parent.named_children if child.type == 'range_clause'), None)
            if clause is None:
                return []
            left, right = clause.child_by_field_name('left'), clause.child_by_field_name('right')
            names = [_text(item, source) for item in left.named_children] if left else []
            variables = [name for name in names if name != '_']
            if not variables or variables[-1] != row_variable or right is None or right.type != 'identifier':
                return []
            table_name = _text(right, source)
            break
        parent = parent.parent
    if table_name is None:
        return []

    pending, table = [root], None
    while pending:
        current = pending.pop()
        pending.extend(current.named_children)
        if current.type != 'composite_literal':
            continue
        type_node = current.child_by_field_name('type')
        slice_element = type_node.child_by_field_name('element') if type_node and type_node.type == 'slice_type' else None
        struct_fields = next((child for child in slice_element.named_children if child.type == 'field_declaration_list'), None) if slice_element and slice_element.type == 'struct_type' else None
        if struct_fields is None:
            continue
        owner = current.parent
        while owner is not None and owner.type not in {'var_spec', 'short_var_declaration'}:
            owner = owner.parent
        if owner is None:
            continue
        declared_name = owner.child_by_field_name('name')
        left_names = owner.child_by_field_name('left')
        names = ([_text(declared_name, source)] if declared_name else
                 [_text(item, source) for item in left_names.named_children] if left_names else [])
        if table_name not in names:
            continue
        fields = []
        for field in struct_fields.named_children:
            fields.extend(_text(child, source) for child in field.named_children if child.type == 'field_identifier')
        if method_field not in fields or url_field not in fields:
            continue
        table = (current.child_by_field_name('body'), fields)
        break
    if table is None or table[0] is None:
        return []

    body, fields = table
    method_index, url_index = fields.index(method_field), fields.index(url_field)
    candidates, seen = [], set()
    for row in body.named_children[:256]:
        row_value = row.named_children[0] if row.named_children else None
        if row_value is None:
            continue
        values = {}
        if row_value.type == 'literal_value':
            items = row_value.named_children
            positional = 0
            for item in items:
                value = item.named_children[0] if item.named_children else None
                if value is None:
                    continue
                if value.type == 'keyed_element':
                    key, keyed_value = value.child_by_field_name('key'), value.child_by_field_name('value')
                    if key is not None and keyed_value is not None:
                        values[_text(key, source).strip()] = keyed_value
                elif positional < len(fields):
                    values[fields[positional]] = value
                    positional += 1
        method_node, url_node = values.get(method_field), values.get(url_field)
        method = _literal(method_node, source) if method_node is not None else None
        raw_url, _ = _resolve_go_url(url_node, source, {}, depth=0) if url_node is not None else (None, False)
        if method is None or method.upper() not in _METHODS or raw_url is None:
            continue
        location = _normalise_url(raw_url, True)
        if 'reason' in location:
            continue
        key = (method.upper(), location['path'])
        if key in seen:
            continue
        seen.add(key)
        candidates.append({'method': key[0], 'path': key[1], 'client': 'http.NewRequest',
                           'confidence': 'inferred',
                           'note': 'method and URL are literal values in a local table-driven request loop'})
    return candidates


def _resolve_go_url(node, source, fields, constants=None, depth=0):
    """Resolve Go `fmt.Sprintf` path templates and literal-plus-dynamic segments."""
    if node is None or depth > 32:
        return None, False
    raw, inferred = _resolve_url(node, source, fields, constants=constants)
    if raw is not None:
        return raw, inferred
    if node.type == 'call_expression':
        function = node.child_by_field_name('function')
        if function is not None and _text(function, source) == 'fmt.Sprintf':
            arguments = node.child_by_field_name('arguments')
            values = arguments.named_children if arguments else []
            template = _literal(values[0], source) if values else None
            if template is not None:
                resolved = _go_format_path(template)
                if resolved is not None:
                    return resolved[0], True
    if node.type == 'binary_expression':
        left, right = node.child_by_field_name('left'), node.child_by_field_name('right')
        if left is None or right is None or source[left.end_byte:right.start_byte].strip() != b'+':
            return None, False
        left_path, left_inferred = _resolve_go_url(left, source, fields, constants, depth + 1)
        right_path, right_inferred = _resolve_go_url(right, source, fields, constants, depth + 1)
        if left_path is not None and right_path is not None:
            return left_path + right_path, left_inferred or right_inferred
        if left_path is not None and ('/' in left_path or '?' in left_path):
            return left_path + '{param}', True
        if right_path is not None and ('/' in right_path or '?' in right_path):
            return '{param}' + right_path, True
    return None, False


def _python_wrappers(root, source, bindings, require_call_sites=True):
    """Resolve simple local functions that forward one URL parameter to HTTP."""
    wrappers, duplicates, suppressed = {}, set(), set()
    suppressed_by_wrapper = {}
    for function in (node for node in _walk_nodes(root) if node.type == 'function_definition'):
        name_node = function.child_by_field_name('name')
        params = function.child_by_field_name('parameters')
        if name_node is None or params is None:
            continue
        parameter_indexes = {}
        positional_index = 0
        positional = True
        for item in params.named_children:
            if item.type in {'keyword_separator', 'list_splat_pattern'}:
                positional = False
                continue
            if item.type in {'identifier', 'typed_parameter', 'default_parameter', 'typed_default_parameter'}:
                if positional:
                    name = item if item.type == 'identifier' else item.child_by_field_name('name')
                    if name is None and item.type == 'typed_parameter':
                        name = next((child for child in item.named_children if child.type == 'identifier'), None)
                    if name is not None:
                        parameter_indexes[_text(name, source)] = positional_index
                positional_index += 1
        calls, pending = [], list(function.named_children)
        while pending:
            node = pending.pop()
            if node is not function and node.type == 'function_definition':
                continue
            pending.extend(node.named_children)
            if node.type != 'call':
                continue
            call_name = _text(node.child_by_field_name('function'), source)
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            match = re.fullmatch(r'([A-Za-z_]\w*)\.(get|post|put|patch|delete|head|options|request)', call_name)
            if not match or match.group(1) not in (bindings or {}):
                continue
            if match.group(2) == 'request':
                method_value = _literal(values[0], source) if values else None
                method = method_value.upper() if method_value else None
                url_arg = values[1] if len(values) > 1 else None
            else:
                method = match.group(2).upper()
                url_arg = values[0] if values else None
            if url_arg is not None and url_arg.type in {'argument', 'value_argument'} and url_arg.named_children:
                url_arg = url_arg.named_children[-1]
            if method in _METHODS and url_arg is not None and url_arg.type == 'identifier' and _text(url_arg, source) in parameter_indexes:
                calls.append((node, method, parameter_indexes[_text(url_arg, source)]))
        if len(calls) != 1:
            continue
        call, method, argument_index = calls[0]
        wrapper_name = _text(name_node, source)
        if wrapper_name in wrappers:
            duplicates.add(wrapper_name)
        wrappers[wrapper_name] = (method, argument_index)
        suppressed.add(call.start_byte)
        suppressed_by_wrapper.setdefault(wrapper_name, set()).add(call.start_byte)
    for name in duplicates:
        wrappers.pop(name, None)
        suppressed_by_wrapper.pop(name, None)
    # Only transfer the helper body to call sites where the URL argument is
    # statically resolvable. Otherwise preserve its unresolved evidence.
    resolved_wrappers, resolved_suppressed = {}, set()
    for name, (method, argument_index) in wrappers.items():
        call_sites = []
        if require_call_sites:
            for candidate in _walk_nodes(root):
                if candidate.type != 'call' or _text(candidate.child_by_field_name('function'), source) != name:
                    continue
                args = candidate.child_by_field_name('arguments')
                values = args.named_children if args else []
                if argument_index >= len(values):
                    continue
                url_arg = values[argument_index]
                if url_arg.type in {'argument', 'value_argument'} and url_arg.named_children:
                    url_arg = url_arg.named_children[-1]
                location = _resolve_url(url_arg, source, {})
                if 'reason' not in location:
                    call_sites.append(candidate)
        if call_sites or not require_call_sites:
            resolved_wrappers[name] = (method, argument_index)
            resolved_suppressed.update(suppressed_by_wrapper.get(name, set()))
    resolved_wrappers['__suppressed_calls__'] = resolved_suppressed
    resolved_wrappers['__suppressed_by_wrapper__'] = {
        name: offsets for name, offsets in suppressed_by_wrapper.items()
        if name in resolved_wrappers
    }
    return resolved_wrappers


def _python_module_name(path, repo_path):
    relative = path.relative_to(repo_path).with_suffix('')
    parts = list(relative.parts)
    if parts and parts[-1] == '__init__':
        parts.pop()
    return '.'.join(parts)


def _python_cross_file_wrappers(repo_path, source_files, cross_file_constants=None):
    """Resolve direct Python HTTP wrappers imported from another local module."""
    from_by_module, definition_sources = {}, {}
    python_files = [path for path in source_files if path.suffix.lower() == '.py']
    for path in python_files:
        try:
            source = read_bytes_or_none(path)
        except OSError:
            source = None
        if source is None:
            continue
        if not re.search(rb'\b(?:requests|httpx|aiohttp|urllib3|tornado\.httpclient)\b', source):
            continue
        tree = Parser(_LANGUAGES['.py'][1]).parse(source)
        if tree.root_node.has_error:
            continue
        local = _python_wrappers(tree.root_node, source, _python_clients(
            tree.root_node, source, (cross_file_constants or {}).get(path.relative_to(repo_path).as_posix(), {})),
                                 require_call_sites=False)
        functions = {name: (value, set(local.get('__suppressed_by_wrapper__', {}).get(name, set())))
                     for name, value in local.items() if name != '__suppressed_calls__'}
        functions.pop('__suppressed_by_wrapper__', None)
        if functions:
            from_by_module[_python_module_name(path, repo_path)] = (path, functions)
            definition_sources[path] = source

    wrappers_by_file, suppressed_by_file = {}, {}
    if not from_by_module:
        return wrappers_by_file, suppressed_by_file
    module_markers = {part for module in from_by_module for part in (module, module.rsplit('.', 1)[-1]) if part}
    for path in python_files:
        source = definition_sources.get(path)
        if source is None:
            try:
                source = read_bytes_or_none(path)
            except OSError:
                source = None
        if source is None:
            continue
        if not any(marker.encode('utf-8') in source for marker in module_markers):
            continue
        module = _python_module_name(path, repo_path)
        package_parts = module.split('.') if path.name == '__init__.py' else module.split('.')[:-1]
        imported = {}
        ambiguous = set()

        def bind(local_name, target_module, function_name=None):
            target = from_by_module.get(target_module)
            if not target:
                return
            if function_name is not None:
                if function_name not in target[1]:
                    return
                item = (target_module, function_name, target[1][function_name])
            else:
                item = (target_module, None, target[1])
            if local_name in imported and imported[local_name] != item:
                ambiguous.add(local_name)
            imported[local_name] = item

        from_re = re.compile(r'(?m)^\s*from\s+([.\w]+)\s+import\s+([A-Za-z_]\w*)(?:\s+as\s+([A-Za-z_]\w*))?')
        for match in from_re.finditer(source.decode('utf-8', 'replace')):
            module_ref, imported_name, alias = match.groups()
            dots = len(module_ref) - len(module_ref.lstrip('.'))
            module_tail = module_ref[dots:]
            if dots:
                base = package_parts[:max(0, len(package_parts) - dots + 1)]
                target_module = '.'.join([*base, *([module_tail] if module_tail else [])])
            else:
                target_module = module_tail
            local_name = alias or imported_name
            bind(local_name, target_module, imported_name)
            bind(local_name, '.'.join(filter(None, (target_module, imported_name))))

        import_re = re.compile(r'(?m)^\s*import\s+([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)(?:\s+as\s+([A-Za-z_]\w*))?')
        for match in import_re.finditer(source.decode('utf-8', 'replace')):
            target_module, alias = match.groups()
            if alias:
                bind(alias, target_module)
            else:
                bind(target_module, target_module)

        if not imported:
            continue
        tree = Parser(_LANGUAGES['.py'][1]).parse(source)
        wrappers, suppressed = {}, set()
        for call in (node for node in _walk_nodes(tree.root_node) if node.type == 'call'):
            name = _text(call.child_by_field_name('function'), source)
            if name in ambiguous:
                continue
            target = imported.get(name)
            if target is None and '.' in name:
                prefix, _, function_name = name.rpartition('.')
                imported_module = imported.get(prefix)
                if imported_module and imported_module[1] is None:
                    target = (imported_module[0], function_name,
                              imported_module[2].get(function_name))
                    if target[2] is None:
                        target = None
            if not target or target[1] is None:
                continue
            (method, argument_index), definition_offsets = target[2]
            args = call.child_by_field_name('arguments')
            values = args.named_children if args else []
            if argument_index >= len(values):
                continue
            url_arg = values[argument_index]
            if url_arg.type in {'argument', 'value_argument'} and url_arg.named_children:
                url_arg = url_arg.named_children[-1]
            constants = (cross_file_constants or {}).get(path.relative_to(repo_path).as_posix(), {})
            if 'reason' in _resolve_url(url_arg, source, {}, constants=constants):
                continue
            wrappers[name] = (method, argument_index)
            definition_path = from_by_module[target[0]][0]
            suppressed_by_file.setdefault(definition_path, set()).update(definition_offsets)
        if wrappers:
            wrappers_by_file[path.relative_to(repo_path).as_posix()] = wrappers
    return wrappers_by_file, suppressed_by_file


def _go_bindings(root, source, external_constants=None):
    """Discover literal Go constants and recognizable HTTP client bindings."""
    constants, clients, resty_clients, stack, conflicts, aliases, resty_aliases, fasthttp_aliases, retryable_aliases, nodes = {}, set(), set(), [root], set(), {'http'}, set(), set(), set(), []
    while stack:
        node = stack.pop()
        stack.extend(node.named_children)
        nodes.append(node)
        if node.type == 'import_spec' and _literal(node.child_by_field_name('path'), source) == 'net/http':
            alias = _text(node.child_by_field_name('name'), source) or 'http'
            if alias not in {'.', '_'}:
                aliases.add(alias)
        if node.type == 'import_spec' and (_literal(node.child_by_field_name('path'), source) or '').startswith('github.com/go-resty/resty/'):
            alias = _text(node.child_by_field_name('name'), source) or 'resty'
            if alias not in {'.', '_'}:
                resty_aliases.add(alias)
        if node.type == 'import_spec' and _literal(node.child_by_field_name('path'), source) == 'github.com/valyala/fasthttp':
            alias = _text(node.child_by_field_name('name'), source) or 'fasthttp'
            if alias not in {'.', '_'}:
                fasthttp_aliases.add(alias)
        if node.type == 'import_spec' and _literal(node.child_by_field_name('path'), source) == 'github.com/hashicorp/go-retryablehttp':
            alias = _text(node.child_by_field_name('name'), source) or 'retryablehttp'
            if alias not in {'.', '_'}:
                retryable_aliases.add(alias)
    client_types = {alias + '.Client' for alias in aliases | retryable_aliases}
    for node in nodes:
        if node.type == 'const_spec':
            name, value = node.child_by_field_name('name'), node.child_by_field_name('value')
            if name and value and len(value.named_children) == 1:
                literal = _literal(value.named_children[0], source)
                key = _text(name, source)
                if literal is not None:
                    if key in constants:
                        conflicts.add(key)
                    constants[key] = literal
        elif node.type == 'var_spec':
            name, typ = node.child_by_field_name('name'), node.child_by_field_name('type')
            if name and typ and _text(typ, source).lstrip('*') in client_types:
                clients.add(_text(name, source))
            if name and typ and any(re.fullmatch(re.escape(alias) + r'\.Client', _text(typ, source).lstrip('*')) for alias in resty_aliases):
                resty_clients.add(_text(name, source))
        elif node.type == 'parameter_declaration':
            typ = node.child_by_field_name('type')
            if typ and _text(typ, source).lstrip('*') in client_types:
                for name in node.children_by_field_name('name'):
                    clients.add(_text(name, source))
            if typ and any(re.fullmatch(re.escape(alias) + r'\.Client', _text(typ, source).lstrip('*')) for alias in resty_aliases):
                for name in node.children_by_field_name('name'):
                    resty_clients.add(_text(name, source))
        elif node.type == 'short_var_declaration':
            left, right = node.child_by_field_name('left'), node.child_by_field_name('right')
            if left and right and len(left.named_children) == len(right.named_children) == 1:
                name, value = left.named_children[0], _text(right.named_children[0], source)
                if name.type == 'identifier' and any(re.match(r'^&?' + re.escape(typ) + r'\s*\{', value) for typ in client_types):
                    clients.add(_text(name, source))
                if name.type == 'identifier' and any(re.fullmatch(re.escape(alias) + r'\.New\(\)', value) for alias in resty_aliases):
                    resty_clients.add(_text(name, source))
                if name.type == 'identifier' and any(re.fullmatch(re.escape(alias) + r'\.NewClient\(\)', value) for alias in retryable_aliases):
                    clients.add(_text(name, source))
    for key in conflicts:
        constants.pop(key, None)
    resty_base_values = {}
    for node in nodes:
        if node.type != 'call_expression':
            continue
        function = node.child_by_field_name('function')
        match = re.fullmatch(r'(.+)\.SetBaseURL', _text(function, source)) if function else None
        if not match:
            continue
        receiver = match.group(1)
        if receiver not in resty_clients and not any(receiver == alias + '.New()' for alias in resty_aliases):
            continue
        args = node.child_by_field_name('arguments')
        values = args.named_children if args else []
        value = values[0] if values else None
        if value is not None and value.type == 'argument' and value.named_children:
            value = value.named_children[-1]
        merged_constants = {**(external_constants or {}), **constants}
        resolved, _ = _resolve_url(value, source, {}, constants=merged_constants)
        resty_base_values.setdefault(receiver, []).append(resolved)
    resty_base_urls = {name: values[0] for name, values in resty_base_values.items()
                       if len(values) == 1 and values[0] is not None}
    resty_unknown_bases = {name for name, values in resty_base_values.items()
                           if len(values) != 1 or values[0] is None}
    return {'constants': constants, 'clients': clients, 'aliases': aliases, 'resty_clients': resty_clients,
            'retryable_aliases': retryable_aliases, 'resty_aliases': resty_aliases, 'fasthttp_aliases': fasthttp_aliases,
            'resty_base_urls': resty_base_urls, 'resty_unknown_bases': resty_unknown_bases}


def _angular_receivers(node, source):
    parent = _parent_of_type(node, {'class_declaration', 'class'})
    if parent is None:
        return set()
    result, stack = set(), [parent]
    while stack:
        child = stack.pop()
        stack.extend(child.named_children)
        if child.type == 'required_parameter':
            typ = child.child_by_field_name('type')
            name = child.child_by_field_name('pattern')
            if name and typ and re.search(r'\bHttpClient\b', _text(typ, source)) and any(n.type == 'accessibility_modifier' for n in child.named_children):
                result.add('this.' + _text(name, source))
        elif child.type == 'public_field_definition':
            name, value = child.child_by_field_name('name'), child.child_by_field_name('value')
            if name and value and re.fullmatch(r'inject\(\s*HttpClient\s*\)', _text(value, source)):
                result.add('this.' + _text(name, source))
    return result


def _csharp_uri_builder_from_creation(node, source, constants=None):
    if node is None or node.type != 'object_creation_expression':
        return None
    type_node = node.child_by_field_name('type')
    if not type_node or _text(type_node, source).split('.')[-1] != 'UriBuilder':
        return None
    args = node.child_by_field_name('arguments')
    values = args.named_children if args else []
    base = None
    if values:
        first = values[0].named_children[-1] if values[0].type == 'argument' and values[0].named_children else values[0]
        base, _ = _resolve_url(first, source, {}, constants=constants)
    initializer = node.child_by_field_name('initializer')
    path, has_path = None, False
    if initializer is not None:
        for item in initializer.named_children:
            if item.type != 'assignment_expression' or _text(item.child_by_field_name('left'), source) != 'Path':
                continue
            has_path = True
            path, _ = _resolve_url(item.child_by_field_name('right'), source, {}, constants=constants)
            break
    if has_path:
        # A Path initializer we cannot resolve must not fall back to the bare base URL.
        return _compose_uri_builder_path(base, path) if path is not None else None
    return base


def _compose_uri_builder_path(base, path):
    if path is None:
        return None
    if not path.startswith('/'):
        path = '/' + path
    if base and re.match(r'^[A-Za-z][A-Za-z0-9+.-]*://', base):
        parts = urlsplit(base)
        return parts._replace(path=path, query='', fragment='').geturl()
    return path


def _csharp_uri_builder_bindings(root, source, external_constants=None):
    declarations = {}
    assignments = defaultdict(list)
    for node in sorted(_walk_nodes(root), key=lambda item: item.start_byte):
        if node.type == 'variable_declaration':
            declared_type = node.child_by_field_name('type')
            for item in node.named_children:
                if item.type != 'variable_declarator':
                    continue
                name = item.child_by_field_name('name')
                value = item.named_children[-1] if len(item.named_children) > 1 else None
                if not name or value is None:
                    continue
                value_node = value
                while value_node.type in {'parenthesized_expression', 'cast_expression'} and value_node.named_children:
                    value_node = value_node.named_children[-1]
                object_node = value_node if value_node.type == 'object_creation_expression' else None
                type_text = _text(declared_type, source).split('.')[-1] if declared_type else ''
                if object_node is None or _text(object_node.child_by_field_name('type'), source).split('.')[-1] != 'UriBuilder':
                    continue
                if type_text not in {'UriBuilder', 'var', 'implicit_type'}:
                    continue
                key = _text(name, source)
                declarations.setdefault(key, []).append(_csharp_uri_builder_from_creation(object_node, source, external_constants))
        elif node.type == 'assignment_expression':
            left, right = node.child_by_field_name('left'), node.child_by_field_name('right')
            if not left or not right or left.type != 'member_access_expression':
                continue
            if _text(left.child_by_field_name('name'), source) != 'Path':
                continue
            receiver = left.child_by_field_name('expression')
            if receiver is None or receiver.type != 'identifier':
                continue
            path, _ = _resolve_url(right, source, {}, constants=external_constants)
            assignments[_text(receiver, source)].append((node.start_byte, path))
    bases, ambiguous = {}, set()
    for name, values in declarations.items():
        if len(values) != 1:
            ambiguous.add(name)
        else:
            bases[name] = values[0]
    return {'uri_builder_bases': bases, 'uri_builder_paths': dict(assignments), 'uri_builder_ambiguous': ambiguous}


def _resolve_csharp_url(node, source, bindings, external_constants=None, at_byte=None):
    if node is not None and node.type == 'member_access_expression' and _text(node.child_by_field_name('name'), source) == 'Uri':
        receiver = node.child_by_field_name('expression')
        if receiver is not None and receiver.type == 'identifier':
            name = _text(receiver, source)
            if name in (bindings or {}).get('uri_builder_ambiguous', set()):
                return None
            bases = (bindings or {}).get('uri_builder_bases', {})
            paths = (bindings or {}).get('uri_builder_paths', {}).get(name, [])
            if name in bases:
                base = bases[name]
                eligible = [path for offset, path in paths if at_byte is None or offset < at_byte]
                if eligible:
                    return _compose_uri_builder_path(base, eligible[-1])
                return base
    return _resolve_url(node, source, {}, constants=external_constants)[0]


def _csharp_clients(root, source, external_constants=None):
    names, restsharp, factories, webclients, stack = set(), set(), set(), set(), [root]
    webrequests = {}
    uri_builder_bindings = _csharp_uri_builder_bindings(root, source, external_constants)
    configured_bases, base_conflicts, registered_names = {}, set(), set()
    for node in _walk_nodes(root):
        if node.type != 'invocation_expression':
            continue
        function = _text(node.child_by_field_name('function'), source)
        if not function.endswith('.AddHttpClient'):
            continue
        args = node.child_by_field_name('arguments')
        values = args.named_children if args else []
        name = _literal(values[0].named_children[-1], source) if values and values[0].named_children else None
        name = name or ''
        if name in registered_names:
            base_conflicts.add(name)
            configured_bases.pop(name, None)
            continue
        registered_names.add(name)
        lambda_arg = next((value for value in values if any(child.type == 'lambda_expression'
                            for child in _walk_nodes(value))), None)
        lambdas = [child for child in _walk_nodes(lambda_arg) if child.type == 'lambda_expression'] if lambda_arg else []
        assignments = []
        for lambda_node in lambdas:
            for item in _walk_nodes(lambda_node):
                if item.type != 'assignment_expression':
                    continue
                left = item.child_by_field_name('left')
                if left and _text(left, source).endswith('.BaseAddress'):
                    value, _ = _resolve_url(item.child_by_field_name('right'), source, {},
                                            constants=external_constants)
                    if value is not None:
                        assignments.append(value)
        if len(assignments) == 1:
            configured_bases[name] = assignments[0]
        else:
            base_conflicts.add(name)
    for name in base_conflicts:
        configured_bases.pop(name, None)
    # HttpWebRequest exposes the request URL at construction and the HTTP
    # method through a separate property assignment. Keep only one observation
    # per request object even when both response and stream APIs are called.
    request_urls, request_methods = {}, {}
    for node in _walk_nodes(root):
        if node.type == 'variable_declaration':
            typ = node.child_by_field_name('type')
            for child in node.named_children:
                if child.type != 'variable_declarator':
                    continue
                name = child.child_by_field_name('name')
                value = child.named_children[-1] if len(child.named_children) > 1 else None
                if not name or value is None:
                    continue
                kind = _text(typ, source).split('.')[-1] if typ else ''
                if kind not in {'HttpWebRequest', 'var'}:
                    continue
                create = next((item for item in _walk_nodes(value) if item.type == 'invocation_expression'
                               and re.fullmatch(r'(?:System\.Net\.)?WebRequest\.Create',
                                                _text(item.child_by_field_name('function'), source))), None)
                if create is None:
                    continue
                args = create.child_by_field_name('arguments')
                values = args.named_children if args else []
                arg = values[0].named_children[-1] if values and values[0].named_children else values[0] if values else None
                url = _resolve_csharp_url(arg, source, uri_builder_bindings, external_constants, create.start_byte)
                request_urls[_text(name, source)] = url
    for node in _walk_nodes(root):
        if node.type == 'assignment_expression':
            left = node.child_by_field_name('left')
            right = node.child_by_field_name('right')
            if left and right and left.type == 'member_access_expression':
                field = left.child_by_field_name('name')
                receiver = left.child_by_field_name('expression')
                if field and receiver and _text(field, source) == 'Method' and _text(receiver, source) in request_urls:
                    request_methods[_text(receiver, source)] = _literal(right, source)
    request_sinks = {}
    sink_rank = {'GetResponse': 0, 'GetResponseAsync': 0,
                 'GetRequestStream': 1, 'GetRequestStreamAsync': 1}
    for node in _walk_nodes(root):
        if node.type != 'invocation_expression':
            continue
        function = node.child_by_field_name('function')
        if function is None or function.type != 'member_access_expression':
            continue
        field, receiver = function.child_by_field_name('name'), function.child_by_field_name('expression')
        if not field or not receiver or _text(field, source) not in sink_rank:
            continue
        name = _text(receiver, source)
        if name not in request_urls:
            continue
        candidate = (sink_rank[_text(field, source)], node)
        if name not in request_sinks or candidate[0] < request_sinks[name][0]:
            request_sinks[name] = candidate
    for request, (_, sink) in request_sinks.items():
        method = request_methods.get(request, 'GET')
        if method is None or method.upper() not in _METHODS:
            webrequests[sink.start_byte] = {'reason': 'dynamic or unsupported method'}
        else:
            webrequests[sink.start_byte] = {
                'method': method.upper(), 'client': 'HttpWebRequest.' + _text(
                    sink.child_by_field_name('function').child_by_field_name('name'), source),
                'url': request_urls[request],
            }
    client_bases, unknown_client_bases = {}, set()
    # Collect declared factories before walking local variables so source order
    # does not affect IHttpClientFactory.CreateClient() binding.
    scan = [root]
    while scan:
        current = scan.pop()
        scan.extend(current.named_children)
        if current.type == 'parameter':
            typ, name = current.child_by_field_name('type'), current.child_by_field_name('name')
            if typ and name and _text(typ, source).split('.')[-1] == 'IHttpClientFactory':
                factories.add(_text(name, source))
    while stack:
        node = stack.pop()
        stack.extend(node.named_children)
        if node.type == 'variable_declaration':
            typ = node.child_by_field_name('type')
            for child in node.named_children:
                if child.type != 'variable_declarator':
                    continue
                name = child.child_by_field_name('name')
                value = child.named_children[-1] if len(child.named_children) > 1 else None
                kind = _text(typ, source).split('.')[-1] if typ else ''
                if kind == 'var' and value and value.type == 'object_creation_expression':
                    kind = _text(value.child_by_field_name('type'), source).split('.')[-1]
                if name and kind in {'HttpClient', 'RestClient', 'IHttpClientFactory', 'WebClient'}:
                    target = restsharp if kind == 'RestClient' else factories if kind == 'IHttpClientFactory' else webclients if kind == 'WebClient' else names
                    target.add(_text(name, source))
                elif name and value and value.type == 'invocation_expression':
                    call = _text(value.child_by_field_name('function'), source)
                    match = re.fullmatch(r'([A-Za-z_]\w*)\.CreateClient', call)
                    if match and match.group(1) in factories:
                        client_name = _text(name, source)
                        names.add(client_name)
                        args = value.child_by_field_name('arguments')
                        values = args.named_children if args else []
                        configured_name = _literal(values[0].named_children[-1], source) if values and values[0].named_children else ''
                        if configured_name in configured_bases:
                            client_bases[client_name] = configured_bases[configured_name]
                        elif configured_name in registered_names:
                            unknown_client_bases.add(client_name)
        elif node.type == 'parameter':
            typ, name = node.child_by_field_name('type'), node.child_by_field_name('name')
            kind = _text(typ, source).split('.')[-1] if typ else ''
            if typ and name and kind in {'HttpClient', 'RestClient', 'IHttpClientFactory', 'WebClient'}:
                target = restsharp if kind == 'RestClient' else factories if kind == 'IHttpClientFactory' else webclients if kind == 'WebClient' else names
                target.add(_text(name, source))
    return {'http_clients': names, 'restsharp_clients': restsharp, 'http_client_factories': factories,
            'web_clients': webclients, 'http_client_bases': client_bases,
            'http_client_base_unknown': unknown_client_bases, 'http_webrequest_calls': webrequests,
            **uri_builder_bindings}


def _csharp_request_object(node, source):
    """Find an inline or same-block request constructor before the send."""
    arguments = node.child_by_field_name('arguments')
    if not arguments or not arguments.named_children:
        return None
    arg = arguments.named_children[0]
    value = arg.named_children[-1] if arg.type == 'argument' and arg.named_children else arg
    if value.type == 'object_creation_expression':
        return value
    if value.type != 'identifier':
        return None
    name = _text(value, source)
    block = node.parent
    while block is not None and block.type != 'block':
        block = block.parent
    if block is None:
        return None
    candidates = []
    for statement in block.named_children:
        if statement.start_byte >= node.start_byte:
            break
        if statement.type == 'local_declaration_statement':
            for child in _walk_nodes(statement):
                if child.type == 'variable_declarator' and _text(child.child_by_field_name('name'), source) == name:
                    candidates.extend(item for item in child.named_children if item.type == 'object_creation_expression')
        for child in _walk_nodes(statement):
            if child.type == 'assignment_expression':
                target = _text(child.child_by_field_name('left'), source)
                if target == name or target.startswith(name + '.'):
                    return None
    return candidates[0] if len(candidates) == 1 else None


def _csharp_restsharp_request(request, source):
    if request is None or _text(request.child_by_field_name('type'), source).split('.')[-1] != 'RestRequest':
        return None
    arguments = request.child_by_field_name('arguments')
    values = arguments.named_children if arguments else []
    url = values[0].named_children[-1] if values and values[0].named_children else None
    method = 'GET'
    if len(values) > 1:
        method_text = _text(values[1], source).rsplit('.', 1)[-1].strip(')')
        if method_text in {'Get', 'Post', 'Put', 'Patch', 'Delete', 'Head', 'Options'}:
            method = method_text.upper()
    return {'method': method, 'url': url}


def _java_http_clients(root, source, external_constants=None):
    names, stack = {'RestTemplate': set(), 'WebClient': set(), 'VertxWebClient': set(), 'RestClient': set(), 'OkHttpClient': set(), 'HttpClient': set(), 'CloseableHttpClient': set(), 'HttpURLConnection': set(), 'JaxRsClient': set()}, [root]
    has_jaxrs_client = bool(re.search(rb'(?m)^\s*import\s+(?:jakarta|javax)\.ws\.rs\.client\.(?:Client|\*)\s*;', source))
    has_vertx_webclient = bool(re.search(rb'(?m)^\s*import\s+io\.vertx\.ext\.web\.client\.WebClient\s*;', source))
    has_spring_webclient = bool(re.search(rb'(?m)^\s*import\s+org\.springframework\.web\.(?:reactive\.)?function\.client\.WebClient\s*;', source))
    request_candidates, request_conflicts, client_bases, client_base_conflicts = {}, set(), {}, set()
    url_values, url_value_counts, url_connection_candidates = {}, defaultdict(int), {}
    for declaration in _walk_nodes(root):
        if declaration.type != 'local_variable_declaration' or _text(
                declaration.child_by_field_name('type'), source).split('.')[-1] != 'URL':
            continue
        for child in declaration.named_children:
            if child.type != 'variable_declarator':
                continue
            variable, value = child.child_by_field_name('name'), child.child_by_field_name('value')
            if variable is None or value is None:
                continue
            created = next((item for item in _walk_nodes(value)
                            if item.type == 'object_creation_expression'
                            and _text(item.child_by_field_name('type'), source).split('.')[-1] == 'URL'), None)
            args = created.child_by_field_name('arguments') if created else None
            values = args.named_children if args else []
            url_name = _text(variable, source)
            url_value_counts[url_name] += 1
            url_values[url_name] = (
                _resolve_url(values[0].named_children[-1] if values and values[0].type == 'argument' else values[0],
                             source, {}, constants=external_constants)[0] if values else None)
    for name, count in url_value_counts.items():
        if count != 1:
            url_values.pop(name, None)
    url_open_streams = {}
    unirest_base_calls = []
    for item in _walk_nodes(root):
        if item.type == 'method_invocation' and _text(item.child_by_field_name('name'), source) == 'defaultBaseUrl':
            receiver = item.child_by_field_name('object')
            if receiver is not None and _text(receiver, source) == 'Unirest.config()':
                args = item.child_by_field_name('arguments')
                values = args.named_children if args else []
                value = values[0].named_children[-1] if values and values[0].type == 'argument' and values[0].named_children else values[0] if values else None
                unirest_base_calls.append(_resolve_url(value, source, {}, constants=external_constants)[0] if value is not None and len(values) == 1 else None)
        if item.type != 'method_invocation' or _text(item.child_by_field_name('name'), source) != 'openStream':
            continue
        receiver = item.child_by_field_name('object')
        raw = None
        if receiver is not None and receiver.type == 'object_creation_expression' and _text(
                receiver.child_by_field_name('type'), source).split('.')[-1] == 'URL':
            args = receiver.child_by_field_name('arguments')
            values = args.named_children if args else []
            value = values[0].named_children[-1] if values and values[0].type == 'argument' and values[0].named_children else values[0] if values else None
            raw = _resolve_url(value, source, {}, constants=external_constants)[0] if value is not None else None
        elif receiver is not None and receiver.type == 'identifier' and _text(receiver, source) in url_value_counts:
            key = _text(receiver, source)
            raw = url_values.get(key)
        else:
            continue
        url_open_streams[item.start_byte] = {'method': 'GET', 'url': raw, 'client': 'java.net.URL.openStream'}
    while stack:
        node = stack.pop()
        stack.extend(node.named_children)
        if node.type in {'field_declaration', 'local_variable_declaration', 'formal_parameter'}:
            typ = node.child_by_field_name('type')
            kind = _text(typ, source).split('.')[-1]
            if kind == 'Client' and has_jaxrs_client:
                kind = 'JaxRsClient'
            if kind == 'WebClient' and has_vertx_webclient and not has_spring_webclient:
                kind = 'VertxWebClient'
            if kind == 'URL' and node.type == 'local_variable_declaration':
                continue
            if kind not in names:
                if kind in {'Request', 'HttpRequest'}:
                    for child in node.named_children:
                        if child.type != 'variable_declarator':
                            continue
                        variable = child.child_by_field_name('name')
                        value = child.child_by_field_name('value')
                        if variable is None or value is None:
                            continue
                        record = _java_jdk_http_request_builder(value, source, external_constants) if kind == 'HttpRequest' else _java_okhttp_builder(value, source, external_constants)
                        if record is None:
                            continue
                        key = _text(variable, source)
                        if key in request_candidates:
                            request_conflicts.add(key)
                        request_candidates[key] = record
                continue
            name = node.child_by_field_name('name')
            if name:
                names[kind].add(_text(name, source))
            for child in node.named_children:
                if child.type == 'variable_declarator':
                    name = child.child_by_field_name('name')
                    if name:
                        client_name = _text(name, source)
                        names[kind].add(client_name)
                        value = child.child_by_field_name('value')
                        if kind in {'WebClient', 'RestClient', 'RestTemplate'} and value is not None:
                            invocations = [item for item in _walk_nodes(value) if item.type == 'method_invocation']
                            base_methods = ({'baseUrl', 'baseUri'} if kind in {'WebClient', 'RestClient'}
                                            else {'rootUri'})
                            base_calls = [item for item in invocations
                                          if _text(item.child_by_field_name('name'), source) in base_methods]
                            if len(base_calls) == 1:
                                args = base_calls[0].child_by_field_name('arguments')
                                values = args.named_children if args else []
                                base = _resolve_url(values[0], source, {}, constants=external_constants)[0] if len(values) == 1 else None
                                if client_name in client_bases:
                                    client_base_conflicts.add(client_name)
                                client_bases[client_name] = base
                            elif not base_calls:
                                creates = [item for item in invocations
                                           if _text(item.child_by_field_name('name'), source) == 'create'
                                           and _text(item.child_by_field_name('object'), source).split('.')[-1] == kind]
                                if len(creates) == 1:
                                    args = creates[0].child_by_field_name('arguments')
                                    values = args.named_children if args else []
                                    if values:
                                        base = _resolve_url(values[0], source, {}, constants=external_constants)[0] if len(values) == 1 else None
                                        if client_name in client_bases:
                                            client_base_conflicts.add(client_name)
                                        client_bases[client_name] = base
                        if kind == 'HttpURLConnection' and value is not None:
                            invocation = next((item for item in _walk_nodes(value)
                                               if item.type == 'method_invocation'
                                               and _text(item.child_by_field_name('name'), source) == 'openConnection'), None)
                            if invocation is not None:
                                receiver = invocation.child_by_field_name('object')
                                url_node = None
                                if receiver is not None and receiver.type == 'object_creation_expression' and _text(
                                        receiver.child_by_field_name('type'), source).split('.')[-1] == 'URL':
                                    args = receiver.child_by_field_name('arguments')
                                    values = args.named_children if args else []
                                    url_node = (values[0].named_children[-1] if values and values[0].type == 'argument'
                                                and values[0].named_children else values[0] if values else None)
                                elif receiver is not None and receiver.type == 'identifier':
                                    url_node_value = url_values.get(_text(receiver, source))
                                else:
                                    url_node_value = None
                                if url_node is not None:
                                    url_node_value = _resolve_url(url_node, source, {}, constants=external_constants)[0]
                                url_connection_candidates.setdefault(client_name, []).append(url_node_value)
    url_connection_urls = {name: values[0] for name, values in url_connection_candidates.items()
                           if len(values) == 1}
    setters, sinks = {}, {}
    for item in _walk_nodes(root):
        if item.type != 'method_invocation':
            continue
        receiver = _text(item.child_by_field_name('object'), source).removeprefix('this.')
        verb = _text(item.child_by_field_name('name'), source)
        if receiver not in url_connection_urls:
            continue
        if verb == 'setRequestMethod':
            args = item.child_by_field_name('arguments')
            values = args.named_children if args else []
            method_node = values[0].named_children[-1] if values and values[0].type == 'argument' and values[0].named_children else values[0] if values else None
            method = _literal(method_node, source)
            setters.setdefault(receiver, []).append(method.upper() if method and method.upper() in _METHODS else None)
        elif verb in {'getResponseCode', 'getInputStream', 'connect', 'getOutputStream'}:
            sinks.setdefault(receiver, []).append((item.start_byte, verb))
    url_connection_calls = {}
    for receiver, url in url_connection_urls.items():
        methods = setters.get(receiver, [])
        method_values = {method for method in methods if method is not None}
        method = next(iter(method_values)) if len(method_values) == 1 and all(methods) else 'GET' if not methods else None
        available_sinks = sinks.get(receiver, [])
        # One request can read its status and body; keep a single outbound call site.
        selected = next((item for item in available_sinks if item[1] == 'getResponseCode'), None)
        selected = selected or next((item for item in available_sinks if item[1] == 'getInputStream'), None)
        selected = selected or next((item for item in available_sinks if item[1] == 'connect'), None)
        if selected is None:
            selected = next((item for item in available_sinks if item[1] == 'getOutputStream' and methods), None)
        if selected is not None:
            url_connection_calls[receiver] = {'url': url, 'method': method, 'sink': selected[0]}
    names['OkHttpRequests'] = {key: value for key, value in request_candidates.items() if key not in request_conflicts}
    names['JdkHttpRequests'] = names['OkHttpRequests']
    names['ClientBases'] = {key: (None if key in client_base_conflicts else value)
                            for key, value in client_bases.items()}
    names['UrlConnections'] = url_connection_calls
    names['UrlOpenStreams'] = url_open_streams
    names['UnirestBaseConfigured'] = bool(unirest_base_calls)
    names['UnirestBaseURL'] = unirest_base_calls[0] if len(unirest_base_calls) == 1 else None
    return names


def _java_okhttp_builder(request, source, external_constants=None):
    if request is None or not re.search(r'\b(?:okhttp3\.)?Request\.Builder\s*\(', _text(request, source)):
        return None
    chain = [node for node in _walk_nodes(request) if node.type == 'method_invocation']
    if not any(_text(node.child_by_field_name('name'), source) == 'build' for node in chain):
        return None
    url_calls = [node for node in chain if _text(node.child_by_field_name('name'), source) == 'url']
    if len(url_calls) != 1:
        return {'reason': 'dynamic or unsupported URL'}
    url_args = url_calls[0].child_by_field_name('arguments')
    url_values = url_args.named_children if url_args else []
    raw, _ = _resolve_url(url_values[0], source, {}, constants=external_constants) if len(url_values) == 1 else (None, False)
    location = _normalise_url(raw, True)
    if 'reason' in location:
        return location
    method = 'GET'
    for call in sorted(chain, key=lambda node: node.start_byte):
        name = _text(call.child_by_field_name('name'), source).lower()
        if name in {'get', 'post', 'put', 'patch', 'delete', 'head'}:
            method = name.upper()
        elif name == 'method':
            args = call.child_by_field_name('arguments')
            values = args.named_children if args else []
            value = _literal(values[0], source) if values else None
            if value is None or value.upper() not in _METHODS:
                return {'reason': 'dynamic or unsupported method'}
            method = value.upper()
    return {'method': method, 'path': location['path'], 'note': location.get('note')}


def _java_jdk_http_request_builder(request, source, external_constants=None):
    if request is None or not re.search(r'\bHttpRequest\.newBuilder\s*\(', _text(request, source)):
        return None
    chain = [node for node in _walk_nodes(request) if node.type == 'method_invocation']
    if not any(_text(node.child_by_field_name('name'), source) == 'build' for node in chain):
        return None
    builders = [node for node in chain if _text(node.child_by_field_name('name'), source) == 'newBuilder']
    if len(builders) != 1:
        return {'reason': 'dynamic or unsupported URL'}
    args = builders[0].child_by_field_name('arguments')
    values = args.named_children if args else []
    uri = values[0] if values else None
    if uri is None:
        uri_calls = [node for node in chain if _text(node.child_by_field_name('name'), source) == 'uri']
        if len(uri_calls) != 1:
            return {'reason': 'dynamic or unsupported URL'}
        uri_args = uri_calls[0].child_by_field_name('arguments')
        uri_values = uri_args.named_children if uri_args else []
        uri = uri_values[0] if uri_values else None
    if uri is not None and uri.type == 'argument' and uri.named_children:
        uri = uri.named_children[-1]
    raw, _ = _resolve_url(uri, source, {}, constants=external_constants)
    location = _normalise_url(raw, True)
    if 'reason' in location:
        return location
    method = 'GET'
    for call in sorted(chain, key=lambda node: node.start_byte):
        name = _text(call.child_by_field_name('name'), source)
        if name in _METHODS:
            method = name
        elif name == 'method':
            method_args = call.child_by_field_name('arguments')
            method_values = method_args.named_children if method_args else []
            method_arg = method_values[0].named_children[-1] if method_values and method_values[0].named_children else method_values[0] if method_values else None
            raw = _literal(method_arg, source) if method_arg is not None else None
            if not raw or raw.upper() not in _METHODS:
                return {'reason': 'dynamic or unsupported method'}
            method = raw.upper()
    return {'method': method, 'path': location['path'], 'note': location.get('note')}


def _java_okhttp_call(node, source, bindings):
    operation = _text(node.child_by_field_name('name'), source)
    if operation not in {'execute', 'enqueue'}:
        return None
    new_call = node.child_by_field_name('object')
    if new_call is None or new_call.type != 'method_invocation' or _text(new_call.child_by_field_name('name'), source) != 'newCall':
        return None
    client = _text(new_call.child_by_field_name('object'), source).removeprefix('this.')
    if client not in (bindings or {}).get('OkHttpClient', set()):
        return None
    args = new_call.child_by_field_name('arguments')
    values = args.named_children if args else []
    if len(values) != 1:
        return {'reason': 'dynamic or unsupported request object'}
    request = values[0]
    record = _java_okhttp_builder(request, source)
    if record is None and request.type == 'identifier':
        record = (bindings or {}).get('OkHttpRequests', {}).get(_text(request, source))
    if record is None:
        return {'reason': 'dynamic or unsupported request object'}
    if 'reason' in record:
        return record
    return {'method': record['method'], 'client': client + '.newCall', 'path': record['path'],
            'note': '; '.join(filter(None, (record.get('note'), 'OkHttp request is statically constructed; destination is not verified')))}


def _kotlin_okhttp_clients(root, source, external_constants=None):
    clients, requests, duplicates = set(), {}, set()
    ktor_bases, ktor_duplicates = {}, set()
    for node in _walk_nodes(root):
        if node.type == 'value_parameter':
            name = node.child_by_field_name('name')
            typ = node.child_by_field_name('type')
            if name and typ and _text(typ, source).split('.')[-1] == 'OkHttpClient':
                clients.add(_text(name, source))
        if node.type != 'property_declaration':
            continue
        variable = next((child for child in node.named_children if child.type == 'variable_declaration'), None)
        if variable is None or not variable.named_children:
            continue
        name = _text(variable.named_children[0], source)
        initializer = next((child for child in node.named_children if child.type == 'call_expression'), None)
        if initializer is None:
            continue
        if _kotlin_call_name(initializer, source) == 'OkHttpClient':
            clients.add(name)
        ktor_constructors = [item for item in _walk_nodes(initializer) if item.type == 'call_expression'
                             and _kotlin_call_name(item, source) == 'HttpClient']
        if ktor_constructors:
            default_requests = [item for item in _walk_nodes(initializer) if item.type == 'call_expression'
                                and _kotlin_call_name(item, source) == 'defaultRequest']
            if default_requests:
                url_calls = [item for item in _walk_nodes(default_requests[0]) if item.type == 'call_expression'
                             and _kotlin_call_name(item, source) == 'url']
                base = None
                if len(url_calls) == 1:
                    args = _kotlin_call_arguments(url_calls[0])
                    values = args.named_children if args else []
                    value = values[0].named_children[-1] if len(values) == 1 and values[0].named_children else (values[0] if len(values) == 1 else None)
                    base, _ = _resolve_url(value, source, {}, constants=external_constants)
                if name in ktor_bases:
                    ktor_duplicates.add(name)
                ktor_bases[name] = base
        record = _kotlin_okhttp_builder(initializer, source)
        if record is not None:
            if name in requests:
                duplicates.add(name)
            requests[name] = record
    for name in ktor_duplicates:
        ktor_bases.pop(name, None)
    return {'clients': clients, 'requests': {name: value for name, value in requests.items() if name not in duplicates},
            'ktor_client_bases': ktor_bases}


def _kotlin_jdk_url_connections(root, source, external_constants=None):
    """Resolve literal java.net.URL values used through HttpURLConnection in Kotlin."""
    if b'HttpURLConnection' not in source and b'openStream' not in source:
        return {}
    urls, connections, methods, result = {}, {}, {}, {}
    nodes = list(_walk_nodes(root))

    def scope_of(node):
        parent = _parent_of_type(node, {'function_declaration'})
        return parent.start_byte if parent is not None else None

    for node in nodes:
        if node.type != 'property_declaration':
            continue
        variable = next((child for child in node.named_children if child.type == 'variable_declaration'), None)
        initializer = next((child for child in node.named_children if child is not variable), None)
        if variable is None or not variable.named_children or initializer is None:
            continue
        name = _text(variable.named_children[0], source)
        calls = [item for item in _walk_nodes(initializer) if item.type == 'call_expression']
        url_call = next((item for item in calls if _kotlin_call_name(item, source).split('.')[-1] == 'URL'), None)
        if url_call:
            args = _kotlin_call_arguments(url_call)
            values = args.named_children if args else []
            value = values[0].named_children[-1] if values and values[0].named_children else (values[0] if values else None)
            raw = _resolve_url(value, source, {}, constants=external_constants)[0] if value is not None else None
            urls.setdefault((scope_of(node), name), []).append(raw)
            continue
        connection_call = next((item for item in calls if _kotlin_call_name(item, source) == 'openConnection'), None)
        if connection_call and 'HttpURLConnection' in (_text(variable, source) + _text(initializer, source)):
            function = connection_call.named_children[0] if connection_call.named_children else None
            receiver = _text(function.named_children[0], source) if function and function.type == 'navigation_expression' and function.named_children else ''
            connections.setdefault((scope_of(node), name), []).append(receiver)
    unique_urls = {name: values[0] for name, values in urls.items() if len(values) == 1}
    unique_connections = {name: values[0] for name, values in connections.items() if len(values) == 1}
    for node in nodes:
        if node.type == 'assignment':
            target, value = node.child_by_field_name('left'), node.child_by_field_name('right')
            match = re.fullmatch(r'([A-Za-z_]\w*)\.requestMethod', _text(target, source))
            if match:
                literal = _literal(value, source)
                methods.setdefault((scope_of(node), match.group(1)), []).append(literal.upper() if literal else None)
        elif node.type == 'call_expression' and _kotlin_call_name(node, source) == 'setRequestMethod':
            function = node.named_children[0] if node.named_children else None
            receiver = _text(function.named_children[0], source) if function and function.type == 'navigation_expression' and function.named_children else ''
            args = _kotlin_call_arguments(node)
            values = args.named_children if args else []
            value = values[0].named_children[-1] if values and values[0].named_children else (values[0] if values else None)
            literal = _literal(value, source) if value is not None else None
            methods.setdefault((scope_of(node), receiver), []).append(literal.upper() if literal else None)
    sinks = {'getResponseCode', 'getInputStream', 'getOutputStream', 'connect', 'inputStream', 'outputStream', 'openStream'}
    for node in nodes:
        if node.type == 'call_expression':
            member = node.named_children[0] if node.named_children else None
            operation = _kotlin_call_name(node, source)
            receiver = _text(member.named_children[0], source) if member and member.type == 'navigation_expression' and member.named_children else ''
        elif node.type == 'navigation_expression':
            member = node.named_children[-1] if node.named_children else None
            operation = _text(member, source)
            receiver = _text(node.named_children[0], source) if node.named_children else ''
        else:
            continue
        scope = scope_of(node)
        if operation == 'openStream':
            target = member.named_children[0] if member and member.type == 'navigation_expression' and member.named_children else None
            if target is not None and target.type == 'call_expression' and _kotlin_call_name(target, source).split('.')[-1] == 'URL':
                args = _kotlin_call_arguments(target)
                values = args.named_children if args else []
                value = values[0].named_children[-1] if values and values[0].named_children else (values[0] if values else None)
                raw = _resolve_url(value, source, {}, constants=external_constants)[0] if value is not None else None
            elif target is not None and target.type == 'identifier':
                raw = unique_urls.get((scope, _text(target, source)))
            else:
                continue
            result[node.start_byte] = {'reason': 'dynamic or unsupported URL'} if raw is None else {
                'method': 'GET', 'url': raw, 'client': 'java.net.URL.openStream',
            }
            continue
        connection_key = (scope, receiver)
        if operation not in sinks or connection_key not in unique_connections:
            continue
        url_name = unique_connections[connection_key]
        raw = unique_urls.get((scope, url_name))
        configured = methods.get(connection_key, [])
        method = configured[0] if len(configured) == 1 else None
        if raw is None:
            result[node.start_byte] = {'reason': 'dynamic or unsupported URL'}
        elif configured and (len(configured) != 1 or method not in _METHODS):
            result[node.start_byte] = {'reason': 'dynamic or unsupported method'}
        else:
            result[node.start_byte] = {'method': method or 'GET', 'url': raw,
                                       'client': 'java.net.HttpURLConnection'}
    return result


def _kotlin_call_name(node, source):
    if node is None or node.type != 'call_expression' or not node.named_children:
        return ''
    function = node.named_children[0]
    if function.type == 'navigation_expression' and function.named_children:
        return _text(function.named_children[-1], source)
    return _text(function, source)


def _kotlin_call_arguments(node):
    return next((child for child in node.named_children if child.type == 'value_arguments'), None)


def _kotlin_okhttp_builder(request, source):
    if request is None or not re.search(r'\bRequest\.Builder\s*\(', _text(request, source)):
        return None
    calls = [item for item in _walk_nodes(request) if item.type == 'call_expression']
    if not any(_kotlin_call_name(item, source) == 'build' for item in calls):
        return None
    url_calls = [item for item in calls if _kotlin_call_name(item, source) == 'url']
    if len(url_calls) != 1:
        return {'reason': 'dynamic or unsupported URL'}
    args = _kotlin_call_arguments(url_calls[0])
    values = args.named_children if args else []
    url_arg = values[0].named_children[0] if len(values) == 1 and values[0].named_children else None
    location = _normalise_url(_literal(url_arg, source), True)
    if 'reason' in location:
        return location
    method = 'GET'
    for call in sorted(calls, key=lambda item: item.start_byte):
        name = _kotlin_call_name(call, source).lower()
        if name in {'get', 'post', 'put', 'patch', 'delete', 'head'}:
            method = name.upper()
        elif name == 'method':
            method_args = _kotlin_call_arguments(call)
            method_values = method_args.named_children if method_args else []
            method_arg = method_values[0].named_children[0] if method_values and method_values[0].named_children else None
            value = _literal(method_arg, source)
            if value is None or value.upper() not in _METHODS:
                return {'reason': 'dynamic or unsupported method'}
            method = value.upper()
    return {'method': method, 'path': location['path'], 'note': location.get('note')}


def _kotlin_okhttp_call(node, source, bindings):
    operation = _kotlin_call_name(node, source)
    if operation not in {'execute', 'enqueue'}:
        return None
    nav = node.named_children[0] if node.named_children else None
    new_call = nav.named_children[0] if nav and nav.type == 'navigation_expression' and nav.named_children else None
    if new_call is None or new_call.type != 'call_expression' or _kotlin_call_name(new_call, source) != 'newCall':
        return None
    new_call_nav = new_call.named_children[0] if new_call.named_children else None
    receiver = new_call_nav.named_children[0] if new_call_nav and new_call_nav.type == 'navigation_expression' and new_call_nav.named_children else None
    client = _text(receiver, source)
    if client not in (bindings or {}).get('clients', set()):
        return None
    args = _kotlin_call_arguments(new_call)
    values = args.named_children if args else []
    request = values[0].named_children[0] if len(values) == 1 and values[0].named_children else None
    record = _kotlin_okhttp_builder(request, source)
    if record is None and request is not None and request.type == 'identifier':
        record = (bindings or {}).get('requests', {}).get(_text(request, source))
    if record is None:
        return {'reason': 'dynamic or unsupported request object'}
    if 'reason' in record:
        return record
    return {'method': record['method'], 'client': client + '.newCall', 'path': record['path'],
            'note': '; '.join(filter(None, (record.get('note'), 'OkHttp request is statically constructed; destination is not verified')))}


def _resolve_checked_property_placeholders(value, constants, depth=0):
    if not isinstance(value, str) or depth > 4:
        return None
    pattern = re.compile(r'\$\{([^{}]+)\}')
    matches = list(pattern.finditer(value))
    if not matches:
        return value
    result = value
    for match in reversed(matches):
        expression = match.group(1)
        key, separator, fallback = expression.partition(':')
        canonical = _canonical_config_key(key)
        if canonical in constants.get('__ambiguous_config_keys__', set()):
            return None
        configured = constants.get(canonical)
        if configured is None and key in constants:
            configured = constants[key]
        if configured is None and ('env:' + key) in constants:
            configured = constants['env:' + key]
        if configured is None and separator:
            configured = fallback
        resolved = _resolve_checked_property_placeholders(configured, constants, depth + 1)
        if resolved is None:
            return None
        result = result[:match.start()] + resolved + result[match.end():]
    return result


def _microprofile_rest_client_base(parent, register_args, source, constants):
    if not constants:
        return None
    config_key = None
    for pair in register_args.named_children if register_args else []:
        if pair.type != 'element_value_pair' or _text(pair.child_by_field_name('key'), source) != 'configKey':
            continue
        config_key = _literal(pair.child_by_field_name('value'), source)
        break
    if not config_key:
        package = re.search(rb'(?m)^\s*package\s+([A-Za-z_][\w.]*)\s*;', source)
        type_name = _text(parent.child_by_field_name('name'), source)
        config_key = (package.group(1).decode('ascii', 'ignore') + '.' if package else '') + type_name
    # The MicroProfile spec gives `uri` precedence over `url` when both exist.
    for setting in ('uri', 'url'):
        key = _canonical_config_key(f'{config_key}/mp-rest/{setting}')
        if key in constants.get('__ambiguous_config_keys__', set()):
            return False
        value = constants.get(key)
        if value:
            return value
    return None


def _micronaut_service_base(service_id, constants):
    prefix = _canonical_config_key(f'micronaut.http.services.{service_id}')
    keys = {prefix + '_URL', prefix + '_URLS'}
    keys.update(key for key in constants if key.startswith(prefix + '_URLS_'))
    ambiguous = constants.get('__ambiguous_config_keys__', set())
    if keys & ambiguous:
        return False
    values = {constants[key] for key in keys if isinstance(constants.get(key), str)}
    if not values:
        return None
    paths = set()
    for value in values:
        location = _normalise_url(value, True)
        if 'reason' in location:
            return False
        paths.add(location['path'])
    if len(paths) != 1:
        return False
    return next(iter(values))


def _java_declarative_request(node, source, external_constants=None):
    """A declarative interface describes a potential outgoing request."""
    from aletheore.endpoints import _spring_annotations, _spring_paths_from_args, _spring_join, _spring_request_methods

    def annotations(target):
        return [(_text(ann.child_by_field_name('name'), source).split('.')[-1], ann.child_by_field_name('arguments'))
                for ann in _spring_annotations(target)]

    parent = _parent_of_type(node, {'interface_declaration', 'class_declaration'})
    if parent is None or parent.type != 'interface_declaration':
        return None
    class_annotations = dict(annotations(parent))
    feign = 'FeignClient' in class_annotations
    retrofit = b'retrofit2.http' in source or b'retrofit.http' in source
    exchange = 'HttpExchange' in class_annotations or b'org.springframework.web.service.annotation' in source
    microprofile = 'RegisterRestClient' in class_annotations or b'RegisterRestClient' in source
    micronaut = ('Client' in class_annotations and
                 b'io.micronaut.http.client.annotation' in source)
    if not (feign or retrofit or exchange or microprofile or micronaut):
        return None
    prefixes = ['']
    origin_prefix = ''
    if feign:
        args = class_annotations['FeignClient']
        for pair in args.named_children if args else []:
            if pair.type != 'element_value_pair':
                continue
            key = _text(pair.child_by_field_name('key'), source)
            if key == 'path':
                prefix = _literal(pair.child_by_field_name('value'), source)
                if prefix is None or '${' in prefix:
                    return {'reason': 'dynamic or unsupported URL'}
                prefixes = [prefix]
            elif key == 'url':
                value_node = pair.child_by_field_name('value')
                url = _literal(value_node, source)
                if url is None and value_node is not None and value_node.type == 'string_literal':
                    raw = _text(value_node, source)
                    if len(raw) >= 2 and raw[0] == raw[-1] == '"' and '\\' not in raw:
                        url = raw[1:-1]
                if url is None:
                    return {'reason': 'dynamic or unsupported URL'}
                if '${' in url:
                    url = _resolve_checked_property_placeholders(url, external_constants or {})
                if url is None:
                    return {'reason': 'dynamic or unsupported URL'}
                location = _normalise_url(url, True)
                if 'reason' in location:
                    return location
                origin_prefix = location['path']
    elif exchange and 'HttpExchange' in class_annotations:
        paths, present = _spring_paths_from_args(class_annotations['HttpExchange'], source)
        if present and not paths:
            return {'reason': 'dynamic or unsupported URL'}
        prefixes = paths or ['']
    elif micronaut:
        arguments = class_annotations.get('Client')
        values = arguments.named_children if arguments else []
        client_value, client_id = None, None
        for item in values:
            if item.type == 'element_value_pair':
                key = _text(item.child_by_field_name('key'), source)
                value = _literal(item.child_by_field_name('value'), source)
                if key in {'value', 'url'}:
                    client_value = value
                elif key == 'id':
                    client_id = value
            elif client_value is None:
                client_value = _literal(item, source)
        if client_value is not None and not client_value.startswith(('/', 'http://', 'https://')):
            client_id = client_id or client_value
            client_value = None
        if client_id:
            base_url = _micronaut_service_base(client_id, external_constants or {})
            if base_url is False:
                return {'reason': 'dynamic or unsupported URL'}
            if base_url:
                location = _normalise_url(base_url, True)
                if 'reason' in location:
                    return location
                origin_prefix = location['path']
        if client_value is not None:
            if client_value.startswith(('http://', 'https://')):
                location = _normalise_url(client_value, True)
                if 'reason' in location:
                    return location
                origin_prefix = location['path']
            elif client_value.startswith('/'):
                prefixes = [client_value]
            else:
                return {'reason': 'dynamic or unsupported URL'}
    elif microprofile:
        base_url = _microprofile_rest_client_base(
            parent, class_annotations.get('RegisterRestClient'), source, external_constants)
        if base_url is False:
            return {'reason': 'dynamic or unsupported URL'}
        if base_url:
            location = _normalise_url(base_url, True)
            if 'reason' not in location:
                origin_prefix = location['path']
        if 'Path' in class_annotations:
            paths, present = _spring_paths_from_args(class_annotations['Path'], source)
            if present and not paths:
                return {'reason': 'dynamic or unsupported URL'}
            prefixes = paths or ['']
    if feign and 'RequestMapping' in class_annotations:
        paths, present = _spring_paths_from_args(class_annotations['RequestMapping'], source)
        if present and not paths:
            return {'reason': 'dynamic or unsupported URL'}
        prefixes = [_spring_join(prefix, path) for prefix in prefixes for path in (paths or [''])]
    results = []
    method_annotations = annotations(node)
    microprofile_path_args = next((args for ann, args in method_annotations if ann == 'Path'), None)
    for ann, args in method_annotations:
        verb = re.fullmatch(r'(Get|Post|Put|Patch|Delete)(?:Mapping|Exchange)', ann) if feign or exchange else None
        if retrofit and ann in _METHODS:
            methods = [ann]
        elif microprofile and ann in _METHODS:
            methods = [ann]
        elif micronaut and ann.upper() in _METHODS:
            methods = [ann.upper()]
        elif verb:
            methods = [verb.group(1).upper()]
        elif feign and ann == 'RequestMapping':
            methods = _spring_request_methods(args, source)
            if not methods or any(method not in _METHODS for method in methods):
                return {'reason': 'dynamic or unsupported method'}
        else:
            continue
        path_args = microprofile_path_args if microprofile and ann in _METHODS else args
        paths, present = _spring_paths_from_args(path_args, source) if not microprofile or ann != 'Path' else ([], False)
        if present and not paths:
            return {'reason': 'dynamic or unsupported URL'}
        for path in paths or ['/']:
            path = re.sub(r'\{[A-Za-z_]\w*\}', '{param}', path)
            for prefix in prefixes:
                raw = path if path.startswith(('http://', 'https://', '//')) else _spring_join(_spring_join(origin_prefix, prefix), path)
                location = _normalise_url(raw, True)
                if 'reason' in location:
                    results.append(location)
                    continue
                location['note'] = '; '.join(filter(None, (location.get('note'), 'declarative client interface; invocation and base URL are not verified')))
                results.extend({**location, 'method': method, 'client': ann} for method in methods)
    return results or None


def _kotlin_retrofit_declarative_request(node, source, external_constants=None):
    """Extract Retrofit method annotations from a Kotlin API interface."""
    if node.type != 'function_declaration':
        return None
    parent = _parent_of_type(node, {'class_declaration'})
    if parent is None or not re.match(r'\s*interface\b', _text(parent, source)):
        return None
    imports = {}
    for match in re.finditer(r'(?m)^\s*import\s+retrofit2?\.http\.([A-Za-z_]\w*)(?:\s+as\s+([A-Za-z_]\w*))?',
                             source.decode('utf-8', 'replace')):
        imports[match.group(2) or match.group(1)] = match.group(1)
    wildcard = bool(re.search(rb'(?m)^\s*import\s+retrofit2?\.http\.\*', source))
    if not imports and not wildcard:
        return None
    modifiers = next((child for child in node.named_children if child.type == 'modifiers'), None)
    annotations = [child for child in _walk_nodes(modifiers) if child.type == 'annotation'] if modifiers else []
    method_map = {'GET': 'GET', 'POST': 'POST', 'PUT': 'PUT', 'PATCH': 'PATCH',
                  'DELETE': 'DELETE', 'HEAD': 'HEAD', 'OPTIONS': 'OPTIONS'}
    results = []
    for annotation in annotations:
        text = _text(annotation, source)
        match = re.match(r'@([A-Za-z_]\w*)\s*(?:\((.*)\))?\s*$', text, re.S)
        if not match:
            continue
        annotation_name, argument_text = match.group(1), match.group(2) or ''
        imported_name = imports.get(annotation_name, annotation_name if wildcard else None)
        if imported_name is None:
            continue
        if imported_name in method_map:
            method = method_map[imported_name]
            value_args = next((item for item in _walk_nodes(annotation) if item.type == 'value_arguments'), None)
            first_arg = value_args.named_children[0] if value_args and value_args.named_children else None
            value = first_arg.named_children[-1] if first_arg and first_arg.named_children else None
        elif imported_name == 'HTTP':
            value_args = next((item for item in _walk_nodes(annotation) if item.type == 'value_arguments'), None)
            named_values = {(_text(item.named_children[0], source) if item.named_children else ''): item.named_children[-1]
                            for item in (value_args.named_children if value_args else []) if item.named_children}
            method_value, _ = _resolve_url(named_values.get('method'), source, {}, constants=external_constants)
            if not method_value or method_value.upper() not in _METHODS:
                return {'reason': 'dynamic or unsupported method'}
            method = method_value.upper()
            value = named_values.get('path')
        else:
            continue
        url_names = {alias for alias, original in imports.items() if original == 'Url'} | ({'Url'} if wildcard else set())
        if any(item.type == 'annotation' and (ann_match := re.match(r'@(?:[\w.]+\.)?([A-Za-z_]\w*)\b', _text(item, source)))
               and ann_match.group(1) in url_names for item in _walk_nodes(node)):
            results.append({'reason': 'dynamic or unsupported URL'})
            continue
        raw, _ = _resolve_url(value, source, {}, constants=external_constants) if value is not None else (None, False)
        if raw is None:
            if not argument_text and imported_name in method_map:
                raw = '/'
            else:
                results.append({'reason': 'dynamic or unsupported URL'})
                continue
        raw = re.sub(r'\{[A-Za-z_]\w*\}', '{param}', raw)
        if not raw.startswith('/') and not re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:', raw):
            raw = '/' + raw
        location = _normalise_url(raw, True)
        if 'reason' in location:
            results.append(location)
            continue
        location['note'] = 'declarative Retrofit interface; invocation and base URL are not verified'
        results.append({**location, 'method': method, 'client': 'Retrofit.' + annotation_name})
    return results or None


def _csharp_declarative_request(node, source):
    """Extract declarative Refit and RestEase interface requests."""
    if node.type != 'method_declaration' or not any(marker in source for marker in (b'Refit', b'RestEase')):
        return None
    parent = _parent_of_type(node, {'interface_declaration', 'class_declaration'})
    if parent is None or parent.type != 'interface_declaration':
        return None
    text = _text(node, source)
    results = []
    for match in re.finditer(r'\[\s*(Get|Post|Put|Patch|Delete|Head|Options|Query|Multipart)\s*\(\s*(?:url\s*:\s*)?("(?:\\.|[^"\\])*")', text):
        verb = match.group(1).upper()
        if verb in {'QUERY', 'MULTIPART'}:
            continue
        try:
            raw = json.loads(match.group(2))
        except (json.JSONDecodeError, TypeError):
            raw = None
        if isinstance(raw, str) and raw and not raw.startswith(('/', 'http://', 'https://', '//')):
            raw = '/' + raw
        location = _normalise_url(raw, True)
        if 'reason' in location:
            results.append(location)
        else:
            library = 'RestEase' if b'RestEase' in source and b'Refit' not in source else 'Refit'
            results.append({'method': verb, 'client': library + '.' + match.group(1), **location,
                            'note': f'declarative {library} interface; invocation and base URL are not verified'})
    return results or None


def _php_http_clients(root, source, external_constants=None):
    types = {r'GuzzleHttp\Client', r'\GuzzleHttp\Client', r'GuzzleHttp\ClientInterface', r'\GuzzleHttp\ClientInterface'}
    request_types = {r'GuzzleHttp\Psr7\Request', r'Nyholm\Psr7\Request',
                     r'Laminas\Diactoros\Request', r'Slim\Psr7\Request'}
    nodes, stack, names, bases, unknown_bases, facades = [], [root], set(), {}, set(), {'Http'}
    while stack:
        node = stack.pop()
        stack.extend(node.named_children)
        nodes.append(node)
        if node.type == 'namespace_use_declaration':
            match = re.fullmatch(r'use\s+\\?GuzzleHttp\\(Client|ClientInterface)(?:\s+as\s+(\w+))?\s*;', _text(node, source), re.IGNORECASE)
            if match:
                types.add(match.group(2) or match.group(1))
            match = re.fullmatch(r'use\s+\\?Symfony\\Contracts\\HttpClient\\HttpClientInterface(?:\s+as\s+(\w+))?\s*;', _text(node, source), re.IGNORECASE)
            if match:
                types.add(match.group(1) or 'HttpClientInterface')
            match = re.fullmatch(r'use\s+\\?Psr\\Http\\Client\\ClientInterface(?:\s+as\s+(\w+))?\s*;', _text(node, source), re.IGNORECASE)
            if match:
                types.add(match.group(1) or 'ClientInterface')
            match = re.fullmatch(r'use\s+\\?Illuminate\\Support\\Facades\\Http(?:\s+as\s+(\w+))?\s*;', _text(node, source), re.IGNORECASE)
            if match:
                facades.add(match.group(1) or 'Http')
            match = re.fullmatch(r'use\s+\\?(GuzzleHttp\\Psr7\\Request|Nyholm\\Psr7\\Request|Laminas\\Diactoros\\Request|Slim\\Psr7\\Request)(?:\s+as\s+(\w+))?\s*;', _text(node, source), re.IGNORECASE)
            if match:
                request_types.add(match.group(2) or match.group(1))
    for node in nodes:
        if node.type == 'simple_parameter':
            typ, name = node.child_by_field_name('type'), node.child_by_field_name('name')
            if name and _text(typ, source).lstrip('?') in types:
                names.add(_text(name, source))
        elif node.type == 'assignment_expression':
            name, value = node.child_by_field_name('left'), node.child_by_field_name('right')
            if not name or name.type != 'variable_name' or value is None:
                continue
            client_name = _text(name, source)
            if value.type == 'object_creation_expression' and value.named_children and _text(value.named_children[0], source) in types:
                names.add(client_name)
                args = next((child for child in value.named_children if child.type == 'arguments'), None)
                options = args.named_children[0].named_children[0] if args and args.named_children and args.named_children[0].named_children else None
                base_value = None
                if options and options.type == 'array_creation_expression':
                    for option in options.named_children:
                        if option.type != 'array_element_initializer' or len(option.named_children) < 2:
                            continue
                        key, candidate = option.named_children[0], option.named_children[-1]
                        if _literal(key, source) == 'base_uri':
                            base_value = candidate
                            break
                if base_value is not None:
                    bases[client_name] = _resolve_url(base_value, source, {}, constants=external_constants)[0]
                    if bases[client_name] is None:
                        unknown_bases.add(client_name)
            elif value.type == 'scoped_call_expression' and _text(value.child_by_field_name('name'), source) == 'createForBaseUri':
                scope = _text(value.child_by_field_name('scope'), source).rsplit('\\', 1)[-1]
                if scope == 'HttpClient':
                    names.add(client_name)
                    args = value.child_by_field_name('arguments')
                    base_value = args.named_children[0].named_children[-1] if args and args.named_children and args.named_children[0].named_children else None
                    bases[client_name] = _resolve_url(base_value, source, {}, constants=external_constants)[0]
                    if bases[client_name] is None:
                        unknown_bases.add(client_name)
    return {'php_clients': names, 'php_client_bases': bases, 'php_unknown_bases': unknown_bases,
            'php_request_types': request_types, 'php_http_facades': facades}


def _rust_http_clients(root, source):
    names, types, hyper_clients, hyper_types, hyper_request_types, awc_types, awc_clients, stack = set(), {'reqwest::Client', 'reqwest::blocking::Client'}, set(), set(), set(), set(), set(), [root]
    nodes = []
    while stack:
        node = stack.pop()
        stack.extend(node.named_children)
        nodes.append(node)
        if node.type != 'use_declaration':
            continue
        text = _text(node, source)
        match = re.fullmatch(r'use\s+awc::Client(?:\s+as\s+([A-Za-z_]\w*))?\s*;', text)
        if match:
            awc_types.add(match.group(1) or 'Client')
        match = re.fullmatch(r'use\s+awc::\{([^{}]*)\}\s*;', text, re.DOTALL)
        if match:
            for item in match.group(1).split(','):
                alias = re.fullmatch(r'\s*Client(?:\s+as\s+([A-Za-z_]\w*))?\s*', item)
                if alias:
                    awc_types.add(alias.group(1) or 'Client')
        match = re.fullmatch(r'use\s+reqwest::(?:blocking::)?Client(?:\s+as\s+([A-Za-z_]\w*))?\s*;', text)
        if match:
            types.add(match.group(1) or 'Client')
        match = re.fullmatch(r'use\s+reqwest::\{([^{}]*)\}\s*;', text, re.DOTALL)
        if match:
            for item in match.group(1).split(','):
                alias = re.fullmatch(r'\s*Client(?:\s+as\s+([A-Za-z_]\w*))?\s*', item)
                if alias:
                    types.add(alias.group(1) or 'Client')
        match = re.fullmatch(r'use\s+hyper::(?:client::)?Client(?:\s+as\s+([A-Za-z_]\w*))?\s*;', text)
        if match:
            hyper_types.add(match.group(1) or 'Client')
        match = re.fullmatch(r'use\s+hyper::\{([^{}]*)\}\s*;', text, re.DOTALL)
        if match:
            for item in match.group(1).split(','):
                alias = re.fullmatch(r'\s*Client(?:\s+as\s+([A-Za-z_]\w*))?\s*', item)
                if alias:
                    hyper_types.add(alias.group(1) or 'Client')
                request_alias = re.fullmatch(r'\s*Request(?:\s+as\s+([A-Za-z_]\w*))?\s*', item)
                if request_alias:
                    hyper_request_types.add(request_alias.group(1) or 'Request')
        request_match = re.fullmatch(r'use\s+hyper::Request(?:\s+as\s+([A-Za-z_]\w*))?\s*;', text)
        if request_match:
            hyper_request_types.add(request_match.group(1) or 'Request')
        match = re.fullmatch(r'use\s+hyper_util::client::legacy::Client(?:\s+as\s+([A-Za-z_]\w*))?\s*;', text)
        if match:
            hyper_types.add(match.group(1) or 'Client')
    constructors = {name + '::new' for name in types}
    for node in nodes:
        if node.type == 'parameter':
            pattern, typ = node.child_by_field_name('pattern'), node.child_by_field_name('type')
            if pattern and pattern.type == 'identifier' and _text(typ, source).lstrip('&').strip() in types:
                names.add(_text(pattern, source))
            if pattern and pattern.type == 'identifier' and _text(typ, source).lstrip('&').strip() in hyper_types:
                hyper_clients.add(_text(pattern, source))
            if pattern and pattern.type == 'identifier' and _text(typ, source).lstrip('&').strip() in awc_types:
                awc_clients.add(_text(pattern, source))
        if node.type != 'let_declaration':
            continue
        name, value = node.child_by_field_name('pattern'), node.child_by_field_name('value')
        if name and name.type == 'identifier' and value and value.type == 'call_expression':
            if _text(value.child_by_field_name('function'), source) in constructors:
                names.add(_text(name, source))
            if _text(value.child_by_field_name('function'), source) in {typ + '::new' for typ in hyper_types}:
                hyper_clients.add(_text(name, source))
            if _text(value.child_by_field_name('function'), source) in {typ + '::new' for typ in awc_types} | {typ + '::default' for typ in awc_types}:
                awc_clients.add(_text(name, source))
    hyper_requests, request_conflicts = {}, set()
    for node in nodes:
        if node.type != 'let_declaration':
            continue
        name, value = node.child_by_field_name('pattern'), node.child_by_field_name('value')
        if not name or name.type != 'identifier' or value is None or not hyper_request_types:
            continue
        record = _rust_hyper_request_builder(value, source, hyper_request_types)
        if record is None:
            continue
        key = _text(name, source)
        if key in hyper_requests:
            request_conflicts.add(key)
        hyper_requests[key] = record
    for name in request_conflicts:
        hyper_requests.pop(name, None)
    return {'clients': names, 'constructors': constructors, 'hyper_clients': hyper_clients,
            'hyper_requests': hyper_requests, 'awc_clients': awc_clients}


def _rust_hyper_request_builder(request, source, request_types):
    if request is None:
        return None
    chain = [node for node in _walk_nodes(request) if node.type == 'call_expression']
    builders = [node for node in chain if (match := re.fullmatch(r'([A-Za-z_]\w*)::builder',
                                                                  _text(node.child_by_field_name('function'), source)))
                and match.group(1) in request_types]
    if len(builders) != 1:
        return None
    uri_calls = [node for node in chain if _text(node.child_by_field_name('function'), source).endswith('.uri')]
    if len(uri_calls) != 1:
        return {'reason': 'dynamic or unsupported URL'}
    uri_args = uri_calls[0].child_by_field_name('arguments')
    uri_values = uri_args.named_children if uri_args else []
    uri = uri_values[0] if uri_values else None
    if uri is not None and uri.type == 'argument' and uri.named_children:
        uri = uri.named_children[-1]
    raw, _ = _resolve_url(uri, source, {})
    method = 'GET'
    method_calls = [node for node in chain if _text(node.child_by_field_name('function'), source).endswith('.method')]
    if len(method_calls) > 1:
        return {'reason': 'dynamic or unsupported method'}
    if method_calls:
        args = method_calls[0].child_by_field_name('arguments')
        values = args.named_children if args else []
        value = _text(values[0], source) if values else ''
        match = re.fullmatch(r'(?:hyper::)?Method::(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|TRACE|CONNECT)', value)
        literal = _literal(values[0], source) if values else None
        method = (literal.upper() if literal else match.group(1) if match else None)
        if method not in _METHODS:
            return {'reason': 'dynamic or unsupported method'}
    return {'method': method, 'url': raw}


def _curl_configured_urls(root, source, external_constants=None):
    """Join URL and explicit method settings on a handle within one function.

    Control flow and later mutation are not evaluated; every result is inferred.
    Conflicting or dynamic method options are left unresolved.
    """
    functions, stack = [], [root]
    while stack:
        node = stack.pop()
        stack.extend(node.named_children)
        if node.type == 'function_definition':
            functions.append(node)
    result = {}
    flags = {'CURLOPT_HTTPGET': 'GET', 'CURLOPT_POST': 'POST', 'CURLOPT_UPLOAD': 'PUT', 'CURLOPT_NOBODY': 'HEAD'}
    for function in functions:
        handles, pending = {}, list(function.named_children)
        while pending:
            node = pending.pop()
            if node.type in {'function_definition', 'lambda_expression'}:
                continue
            pending.extend(node.named_children)
            if node.type != 'call_expression' or _text(node.child_by_field_name('function'), source) != 'curl_easy_setopt':
                continue
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            if len(values) < 3 or values[0].type != 'identifier':
                continue
            handle, option = _text(values[0], source), _text(values[1], source)
            info = handles.setdefault(handle, {'urls': [], 'methods': set(), 'unknown': False})
            if option == 'CURLOPT_URL':
                info['urls'].append((node, values[2]))
            elif option in flags:
                if re.fullmatch(r'1(?:[uUlL]*)', _text(values[2], source)):
                    info['methods'].add(flags[option])
                else:
                    info['unknown'] = True
            elif option == 'CURLOPT_CUSTOMREQUEST':
                method = _literal(values[2], source)
                if method and method.upper() in _METHODS:
                    info['methods'].add(method.upper())
                else:
                    info['unknown'] = True
            elif option in {'CURLOPT_POSTFIELDS', 'CURLOPT_MIMEPOST', 'CURLOPT_HTTPPOST'}:
                info['methods'].add('POST')
        for info in handles.values():
            if info['unknown'] or len(info['methods']) != 1:
                continue
            method = next(iter(info['methods']))
            for node, url in info['urls']:
                raw_url, _ = _resolve_url(url, source, {}, constants=external_constants)
                location = _normalise_url(raw_url, True)
                if 'reason' not in location:
                    location['note'] = (location.get('note') or 'cURL handle configuration is inferred') + '; method and URL are configured separately and may change at runtime'
                    result[node.start_byte] = {'method': method, 'client': 'curl_easy_setopt', **location}
    return result


def _cpp_httplib_clients(root, source):
    """Names bound to cpp-httplib clients, including smart-pointer aliases."""
    declarations = [node for node in _walk_nodes(root) if node.type in {'declaration', 'field_declaration'}]
    clients, changed = set(), True
    while changed:
        changed = False
        for node in declarations:
            type_node = node.child_by_field_name('type')
            declarator = node.child_by_field_name('declarator')
            value = declarator.child_by_field_name('value') if declarator and declarator.type == 'init_declarator' else None
            target = declarator
            while target and target.type in {'init_declarator', 'pointer_declarator', 'reference_declarator'}:
                target = target.child_by_field_name('declarator') or (
                    target.named_children[-1] if target.named_children else None)
            if target is None or target.type != 'identifier':
                continue
            name = _text(target, source)
            declared_type = _text(type_node, source) if type_node else ''
            is_client_type = bool(re.fullmatch(r'(?:httplib::)?(?:SSL)?Client', declared_type))
            factory_node = value.child_by_field_name('function') if value and value.type == 'call_expression' else None
            factory = _text(factory_node, source) if factory_node else ''
            is_client_factory = bool(re.fullmatch(
                r'(?:std::)?make_(?:unique|shared)\s*<\s*(?:httplib::)?(?:SSL)?Client\s*>', factory))
            if (is_client_type or is_client_factory) and name not in clients:
                clients.add(name)
                changed = True
                continue
            # A typed or inferred reference to an existing client remains the same
            # client binding. Do not treat arbitrary pointers or `Server` instances
            # as clients.
            if not value or value.type != 'pointer_expression':
                continue
            operand = value.named_children[-1] if value.named_children else None
            if (operand is not None and operand.type == 'identifier'
                    and _text(operand, source) in clients
                    and (declared_type == 'auto' or is_client_type) and name not in clients):
                clients.add(name)
                changed = True
    return clients


def _swift_request_calls(root, source):
    """Resolve local URLRequest initializers and unambiguous method assignments."""
    functions, stack, result = [], [root], {}
    while stack:
        node = stack.pop()
        stack.extend(node.named_children)
        if node.type == 'function_declaration':
            functions.append(node)
    for function in functions:
        declarations, methods, component_assignments, component_urls, sends, pending = {}, {}, {}, {}, [], list(function.named_children)
        while pending:
            node = pending.pop()
            if node.type in {'function_declaration', 'lambda_literal'}:
                continue
            pending.extend(node.named_children)
            if node.type == 'property_declaration':
                pattern, value = node.child_by_field_name('name'), node.child_by_field_name('value')
                identifier = pattern.child_by_field_name('bound_identifier') if pattern else None
                if identifier and value:
                    navigation = next((item for item in _walk_nodes(value) if item.type == 'navigation_expression'), None)
                    if navigation and re.fullmatch(r'[A-Za-z_]\w*\.url', _text(navigation, source)):
                        component_urls[_text(identifier, source)] = _text(navigation, source).split('.')[0]
                if not identifier or value is None or value.type != 'call_expression' or not value.named_children or _text(value.named_children[0], source) != 'URLRequest':
                    continue
                candidates, search = [], [value]
                while search:
                    child = search.pop()
                    search.extend(child.named_children)
                    if child.type == 'call_expression' and child.named_children and _text(child.named_children[0], source) == 'URL':
                        values, queue = [], list(child.named_children[1:])
                        while queue:
                            item = queue.pop()
                            if item.type == 'line_string_literal':
                                values.append(item)
                            else:
                                queue.extend(item.named_children)
                        candidates.extend(values)
                declarations.setdefault(_text(identifier, source), []).append(candidates[0] if len(candidates) == 1 else None)
            elif node.type == 'assignment':
                target, value = node.child_by_field_name('target'), node.child_by_field_name('result')
                match = re.fullmatch(r'([A-Za-z_]\w*)\.httpMethod', _text(target, source))
                if match:
                    literal = _literal(value, source)
                    methods.setdefault(match.group(1), []).append(literal.upper() if literal else None)
                component = re.fullmatch(r'([A-Za-z_]\w*)\.(?:path|percentEncodedPath)', _text(target, source))
                if component:
                    component_assignments.setdefault(component.group(1), []).append(value if _literal(value, source) is not None else None)
            elif node.type == 'call_expression' and node.named_children and _text(node.named_children[0], source) in {'URLSession.shared.data', 'URLSession.shared.dataTask'}:
                sends.append(node)
        for node in sends:
            args = [n for child in node.named_children[1:] for n in _walk_nodes(child) if n.type == 'value_argument']
            request = next((n.child_by_field_name('value') for n in args if _text(n.child_by_field_name('name'), source) in {'for', 'with', 'from'}), None)
            if request is None:
                continue
            key = _text(request, source)
            urls, assigned = declarations.get(key, []), methods.get(key, [])
            if not urls:
                component = component_urls.get(key)
                paths = component_assignments.get(component, []) if component else []
                if len(paths) == 1 and paths[0] is not None:
                    urls = [paths[0]]
            if len(urls) != 1 or urls[0] is None:
                continue
            if any(m not in _METHODS for m in assigned) or len(set(assigned)) > 1:
                result[node.start_byte] = {'reason': 'dynamic or unsupported method'}
                continue
            method = assigned[0] if assigned else 'GET'
            location = _normalise_url(_literal(urls[0], source), True)
            if 'reason' not in location:
                location['note'] = (location.get('note') or 'request configuration is inferred') + '; request can be modified before it is sent'
                result[node.start_byte] = {'method': method, 'client': _text(node.named_children[0], source), **location}
    return result


def _swift_alamofire_call(node, source, external_constants=None):
    if node.type != 'call_expression' or not node.named_children or b'import Alamofire' not in source:
        return None
    function = node.named_children[0]
    name = _text(function, source)
    match = re.fullmatch(r'(AF|Session\.(?:default|shared))\.(request|get|post|put|patch|delete|head|options)', name)
    if not match:
        return None
    receiver, operation = match.groups()
    method = operation.upper() if operation != 'request' else 'GET'
    suffix = node.named_children[1] if len(node.named_children) > 1 else None
    arguments = next((child for child in suffix.named_children if child.type == 'value_arguments'), None) if suffix else None
    values = arguments.named_children if arguments else []
    url = None
    for item in values:
        label = next((child for child in item.named_children if child.type == 'value_argument_label'), None)
        value = next((child for child in item.named_children if child.type != 'value_argument_label'), None)
        if label and _text(label, source) == 'method':
            text = _text(value, source) if value else ''
            verb = re.fullmatch(r'\.(get|post|put|patch|delete|head|options|trace|connect)', text, re.I)
            if not verb:
                return {'reason': 'dynamic or unsupported method'}
            method = verb.group(1).upper()
        elif label is None and url is None:
            url = value
    if method not in _METHODS:
        return {'reason': 'dynamic or unsupported method'}
    raw, _ = _resolve_url(url, source, {}, constants=external_constants)
    location = _normalise_url(raw, True)
    return location if 'reason' in location else {'method': method, 'client': name, **location}


def _walk_nodes(root):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(node.named_children)


def _ruby_client_bindings(root, source, external_constants=None):
    clients, conflicts, unknown_bases = {}, set(), set()
    for node in _walk_nodes(root):
        if node.type != 'assignment':
            continue
        name, value = node.child_by_field_name('left'), node.child_by_field_name('right')
        if name is None or name.type != 'identifier' or value is None or value.type != 'call':
            continue
        if (_text(value.child_by_field_name('receiver'), source) != 'Faraday'
                or _text(value.child_by_field_name('method'), source) != 'new'):
            continue
        client_name = _text(name, source)
        args = value.child_by_field_name('arguments')
        values = args.named_children if args else []
        url_values = [item.child_by_field_name('value') for item in values
                      if item.type == 'pair' and _text(item.child_by_field_name('key'), source).strip(':') == 'url']
        if url_values:
            base = _resolve_url(url_values[0], source, {}, constants=external_constants)[0] if len(url_values) == 1 else None
            if base is None:
                unknown_bases.add(client_name)
        elif values and values[0].type != 'pair':
            base = _resolve_url(values[0], source, {}, constants=external_constants)[0]
            if base is None:
                unknown_bases.add(client_name)
        else:
            base = ''
        if client_name in clients:
            conflicts.add(client_name)
        clients[client_name] = base
    for name in conflicts:
        clients[name] = None
        unknown_bases.add(name)
    return {'faraday_clients': clients, 'faraday_unknown_bases': unknown_bases}


def _extended_client(node, source, language, bindings, external_constants=None):
    method, arg, name = None, None, ''
    client_base = None
    unknown_client_base = False
    ruby_httpx_loaded = (language == 'ruby' and
                         bool(re.search(r'''(?m)^\s*require\s+['"]httpx['"]''',
                                        source.decode('utf-8', 'replace'))))
    if language == 'rust' and node.type == 'call_expression':
        name = _text(node.child_by_field_name('function'), source)
        awc_call = re.fullmatch(r'([A-Za-z_]\w*)\.(get|post|put|patch|delete|head|options)', name)
        if awc_call and awc_call.group(1) in (bindings or {}).get('awc_clients', set()):
            method = awc_call.group(2).upper()
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            arg = values[0] if values else None
            name = 'awc::Client.' + awc_call.group(2)
        else:
            awc_call = None
        common_rust_client = re.fullmatch(r'(surf|isahc)::(get|post|put|patch|delete|head|options)(?:_async)?', name)
        if awc_call:
            pass
        elif common_rust_client:
            method = common_rust_client.group(2).upper()
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            arg = values[0] if values else None
            name = common_rust_client.group(1) + '::' + common_rust_client.group(2)
        elif name == 'reqwest::get':
            method = 'GET'
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            arg = values[0] if values else None
        else:
            ureq = re.fullmatch(r'ureq::(get|post|put|patch|delete|head|options|request)', name)
            if ureq:
                args = node.child_by_field_name('arguments')
                values = args.named_children if args else []
                if ureq.group(1) == 'request':
                    method_value = _literal(values[0], source) if values else None
                    method = method_value.upper() if method_value else None
                    arg = values[1] if len(values) > 1 else None
                else:
                    method = ureq.group(1).upper()
                    arg = values[0] if values else None
                name = 'ureq::' + ureq.group(1)
            else:
                function = node.child_by_field_name('function')
                if function is None or function.type != 'field_expression':
                    return None
                receiver = function.child_by_field_name('value')
                verb = _text(function.child_by_field_name('field'), source)
                direct = receiver is not None and receiver.type == 'call_expression' and _text(receiver.child_by_field_name('function'), source) in (bindings or {}).get('constructors', set())
                hyper_client = _text(receiver, source) in (bindings or {}).get('hyper_clients', set())
                if hyper_client:
                    if verb == 'request':
                        args = node.child_by_field_name('arguments')
                        values = args.named_children if args else []
                        request_name = _text(values[0], source) if values else ''
                        record = (bindings or {}).get('hyper_requests', {}).get(request_name)
                        if record is None:
                            return {'reason': 'dynamic or unsupported request object'}
                        if 'reason' in record:
                            return record
                        location = _normalise_url(record.get('url'), True)
                        return location if 'reason' in location else {
                            'method': record['method'], 'client': 'hyper.Client.request', **location,
                        }
                    elif verb == 'get':
                        method = 'GET'
                        args = node.child_by_field_name('arguments')
                        values = args.named_children if args else []
                        arg = values[0] if values else None
                    else:
                        return None
                    name = 'hyper.Client.' + verb
                elif verb not in {'get', 'post', 'put', 'patch', 'delete', 'head', 'request'} or not (direct or _text(receiver, source) in (bindings or {}).get('clients', set())):
                    return None
                elif verb == 'request':
                    args = node.child_by_field_name('arguments')
                    values = args.named_children if args else []
                    method_text = _text(values[0], source) if values else ''
                    match = re.fullmatch(r'(?:reqwest::)?(?:http::)?Method::(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)', method_text)
                    if not match:
                        return {'reason': 'dynamic or unsupported method'}
                    method = match.group(1)
                else:
                    method = verb.upper()
                if not hyper_client:
                    args = node.child_by_field_name('arguments')
                    values = args.named_children if args else []
                    index = 1 if verb == 'request' else 0
                    arg = values[index] if len(values) > index else None
    elif language == 'ruby' and node.type == 'call':
        receiver = _text(node.child_by_field_name('receiver'), source)
        verb = _text(node.child_by_field_name('method'), source)
        args = node.child_by_field_name('arguments')
        values = args.named_children if args else []
        arg = values[0] if values else None
        constructor = re.fullmatch(r'Net::HTTP::(Get|Post|Put|Patch|Delete|Head|Options|Trace|Connect)', receiver)
        if receiver == 'Net::HTTP' and verb in {'get', 'get_response', 'post', 'post_form'}:
            method = 'GET' if verb.startswith('get') else 'POST'
            if verb.startswith('get') and len(values) > 1 and arg.type == 'string' and values[1].type == 'string':
                arg = values[1]  # Net::HTTP.get(host, path)
        elif constructor and verb == 'new':
            method = constructor.group(1).upper()
        elif receiver == 'RestClient::Request' and verb == 'execute':
            options = {}
            for value in values:
                if value.type == 'pair':
                    key = _text(value.child_by_field_name('key'), source).strip(':')
                    options[key] = value.child_by_field_name('value')
            method_arg = options.get('method')
            method_text = (_text(method_arg, source).strip(':').upper() if method_arg and method_arg.type == 'simple_symbol'
                           else (_literal(method_arg, source) or '').upper())
            if method_text not in _METHODS:
                return {'reason': 'dynamic or unsupported method'}
            method, arg = method_text, options.get('url')
        elif ((receiver == 'HTTPX' or re.fullmatch(r'HTTPX\.with\(.*\)', receiver, re.S))
              and ruby_httpx_loaded
              and verb.lower() in {'get','post','put','patch','delete','head','options','trace','connect','request'}):
            if verb.lower() == 'request':
                raw_method = (_text(values[0], source).strip(':').upper() if values and values[0].type == 'simple_symbol'
                              else (_literal(values[0], source) or '').upper() if values else '')
                if raw_method not in _METHODS or len(values) < 2:
                    return {'reason': 'dynamic or unsupported method'}
                method, arg = raw_method, values[1]
            else:
                method = verb.upper()
            if 'HTTPX.with' in receiver and re.search(r'''(?i)(?:base_url|base_uri)\s*[:=]''', receiver):
                raw, _ = _resolve_url(arg, source, {}, constants=external_constants)
                if raw is None or not (raw.startswith('//') or re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:', raw)):
                    return {'reason': 'dynamic or unsupported URL'}
        elif receiver in {'RestClient', 'HTTP', 'Faraday', 'HTTParty'} and verb.lower() in {'get','post','put','patch','delete','head','options'}:
            method = verb.upper()
        elif receiver in (bindings or {}).get('faraday_clients', {}) and verb.lower() in {'get','post','put','patch','delete','head','options'}:
            method = verb.upper()
            client_base = (bindings or {}).get('faraday_clients', {}).get(receiver)
            unknown_client_base = receiver in (bindings or {}).get('faraday_unknown_bases', set())
        elif not receiver and verb.lower() in {'get','post','put','patch','delete','head','options'}:
            scope = node.parent
            while scope is not None and scope.type not in {'class', 'module'}:
                scope = scope.parent
            has_httparty_include = bool(scope and any(
                child.type == 'call' and _text(child.child_by_field_name('method'), source) == 'include'
                and any(_text(value, source) == 'HTTParty' for value in (child.child_by_field_name('arguments').named_children
                    if child.child_by_field_name('arguments') else []))
                for child in _walk_nodes(scope)
            ))
            if not has_httparty_include:
                return None
            method = verb.upper()
        else:
            # A receiver introduced by a Net::HTTP.start block is also a
            # recognizable HTTP session, although its origin is not known.
            parent = _parent_of_type(node, {'block', 'do_block'})
            outer = parent.parent if parent else None
            params = parent.child_by_field_name('parameters') if parent else None
            if not (outer and outer.type == 'call' and _text(outer.child_by_field_name('receiver'), source) == 'Net::HTTP'
                    and _text(outer.child_by_field_name('method'), source) == 'start' and params and params.named_children
                    and _text(params.named_children[0], source) == receiver and verb.upper() in _METHODS):
                return None
            method = verb.upper()
        name = receiver + '.' + verb
        if arg is not None and arg.type == 'call' and _text(arg.child_by_field_name('method'), source) in {'URI', 'parse'}:
            wrapped = arg.child_by_field_name('arguments')
            arg = wrapped.named_children[0] if wrapped and wrapped.named_children else None
    elif language == 'php' and node.type == 'scoped_call_expression':
        scope, verb = _text(node.child_by_field_name('scope'), source), _text(node.child_by_field_name('name'), source)
        facade_names = (bindings or {}).get('php_http_facades', {'Http'})
        is_facade = scope in facade_names or scope.lstrip('\\') == 'Illuminate\\Support\\Facades\\Http'
        if not is_facade or verb.lower() not in {'get','post','put','patch','delete','head','options','request','send'}:
            return None
        name, method = scope + '::' + verb, verb.upper()
        args = node.child_by_field_name('arguments')
        values = args.named_children if args else []
        if verb.lower() in {'request', 'send'}:
            method_arg = values[0].named_children[0] if values and values[0].type == 'argument' and values[0].named_children else values[0] if values else None
            literal_method = _literal(method_arg, source)
            if literal_method is None or literal_method.upper() not in _METHODS:
                return {'reason': 'dynamic or unsupported method'}
            method, index = literal_method.upper(), 1
            arg = values[index] if len(values) > index else None
        else:
            arg = values[0] if values else None
    elif language == 'php' and node.type == 'member_call_expression':
        receiver_node = node.child_by_field_name('object')
        receiver, verb = _text(receiver_node, source), _text(node.child_by_field_name('name'), source)
        args = node.child_by_field_name('arguments')
        values = args.named_children if args else []
        index = 0
        facade_names = (bindings or {}).get('php_http_facades', {'Http'})
        facade_calls = [item for item in _walk_nodes(receiver_node) if item.type == 'scoped_call_expression']
        facade_call = next((item for item in facade_calls
                            if (_text(item.child_by_field_name('scope'), source) in facade_names
                                or _text(item.child_by_field_name('scope'), source).lstrip('\\') == 'Illuminate\\Support\\Facades\\Http')), None)
        if facade_call is not None and verb.lower() in {'get', 'post', 'put', 'patch', 'delete', 'head', 'options', 'request', 'send'}:
            method = verb.upper()
            if verb.lower() in {'request', 'send'}:
                method_arg = values[0].named_children[0] if values and values[0].type == 'argument' and values[0].named_children else values[0] if values else None
                literal_method = _literal(method_arg, source)
                if literal_method is None or literal_method.upper() not in _METHODS:
                    return {'reason': 'dynamic or unsupported method'}
                method, index = literal_method.upper(), 1
            arg = values[index] if len(values) > index else None
            base_calls = [item for item in facade_calls if _text(item.child_by_field_name('name'), source).lower() == 'baseurl']
            base_values = []
            for item in base_calls:
                base_args = item.child_by_field_name('arguments')
                base_values_from_call = base_args.named_children if base_args else []
                base_arg = (base_values_from_call[0].named_children[0]
                            if base_values_from_call and base_values_from_call[0].type == 'argument'
                            and base_values_from_call[0].named_children
                            else base_values_from_call[0] if base_values_from_call else None)
                base_values.append(_resolve_url(base_arg, source, {}, constants=external_constants)[0])
            client_base = base_values[0] if len(base_values) == 1 else None
            unknown_client_base = bool(base_calls) and (len(base_values) != 1 or client_base is None)
            name = _text(facade_call.child_by_field_name('scope'), source) + '::' + verb
        else:
            if receiver not in (bindings or {}).get('php_clients', set()) or verb.lower() not in {'get', 'post', 'put', 'patch', 'delete', 'head', 'request', 'sendrequest'}:
                return None
            if verb.lower() == 'request':
                method_arg = values[0].named_children[0] if values and values[0].type == 'argument' and values[0].named_children else None
                literal_method = _literal(method_arg, source)
                if literal_method is None or literal_method.upper() not in _METHODS:
                    return {'reason': 'dynamic or unsupported method'}
                method, index = literal_method.upper(), 1
            else:
                method = verb.upper()
            arg = values[index] if len(values) > index else None
            name = receiver + '->' + verb
            if verb.lower() == 'sendrequest':
                request = arg.named_children[0] if arg and arg.type == 'argument' and arg.named_children else arg
                if request is None or request.type != 'object_creation_expression' or not request.named_children:
                    return {'reason': 'dynamic or unsupported URL'}
                if _text(request.named_children[0], source) not in (bindings or {}).get('php_request_types', set()):
                    return {'reason': 'dynamic or unsupported URL'}
                request_args = next((child for child in request.named_children if child.type == 'arguments'), None)
                request_values = request_args.named_children if request_args else []
                request_values = [value.named_children[0] if value.type == 'argument' and value.named_children else value
                                  for value in request_values]
                method_value = _literal(request_values[0], source) if request_values else None
                if method_value is None or method_value.upper() not in _METHODS:
                    return {'reason': 'dynamic or unsupported method'}
                method = method_value.upper()
                arg = request_values[1] if len(request_values) > 1 else None
                if arg is None:
                    return {'reason': 'dynamic or unsupported URL'}
                name = receiver + '->sendRequest'
            client_base = (bindings or {}).get('php_client_bases', {}).get(receiver)
            unknown_client_base = receiver in (bindings or {}).get('php_unknown_bases', set())
    elif language == 'java' and node.type == 'method_invocation':
        url_stream = (bindings or {}).get('UrlOpenStreams', {}).get(node.start_byte)
        if url_stream is not None:
            if url_stream.get('url') is None:
                return {'reason': 'dynamic or unsupported URL'}
            location = _normalise_url(url_stream['url'], True)
            return location if 'reason' in location else {
                'method': 'GET', 'client': url_stream['client'], **location,
            }
        unirest_imported = bool(re.search(rb'(?m)^\s*import\s+(?:static\s+)?kong\.unirest\.Unirest(?:\.|\s*;)', source))
        unirest_receiver = _text(node.child_by_field_name('object'), source)
        unirest_method = _text(node.child_by_field_name('name'), source).lower()
        if unirest_imported and unirest_receiver in {'Unirest', 'kong.unirest.Unirest'}:
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            values = [value.named_children[-1] if value.type == 'argument' and value.named_children else value
                      for value in values]
            if unirest_method in {'get', 'post', 'put', 'patch', 'delete', 'head', 'options', 'trace'}:
                method, url_arg = unirest_method.upper(), values[0] if values else None
            elif unirest_method == 'request':
                request_method = _literal(values[0], source) if values else None
                method = request_method.upper() if request_method and request_method.upper() in _METHODS else None
                url_arg = values[1] if len(values) > 1 else None
                if method is None:
                    return {'reason': 'dynamic or unsupported method'}
            else:
                method = url_arg = None
            if method is not None:
                raw, _ = _resolve_url(url_arg, source, {}, constants=external_constants)
                configured_base = (bindings or {}).get('UnirestBaseURL')
                if ((bindings or {}).get('UnirestBaseConfigured') and raw is not None
                        and not re.match(r'^(?:[A-Za-z][A-Za-z0-9+.-]*:|//)', raw)):
                    if configured_base is None:
                        return {'reason': 'dynamic or unsupported URL'}
                    raw = urljoin(configured_base.rstrip('/') + '/', raw)
                location = _normalise_url(raw, True)
                return location if 'reason' in location else {'method': method, 'client': 'Unirest.' + unirest_method, **location}
        okhttp = _java_okhttp_call(node, source, bindings)
        if okhttp is not None:
            return okhttp
        receiver = _text(node.child_by_field_name('object'), source)
        verb = _text(node.child_by_field_name('name'), source)
        if receiver.removeprefix('this.') in (bindings or {}).get('VertxWebClient', set()):
            vertx_methods = {'get': 'GET', 'getAbs': 'GET', 'post': 'POST', 'postAbs': 'POST',
                             'put': 'PUT', 'putAbs': 'PUT', 'delete': 'DELETE', 'deleteAbs': 'DELETE',
                             'patch': 'PATCH', 'patchAbs': 'PATCH', 'head': 'HEAD', 'headAbs': 'HEAD',
                             'options': 'OPTIONS', 'optionsAbs': 'OPTIONS'}
            if verb in vertx_methods:
                args = node.child_by_field_name('arguments')
                values = args.named_children if args else []
                values = [value.named_children[-1] if value.type == 'argument' and value.named_children else value
                          for value in values]
                if verb.endswith('Abs') and values:
                    url_arg = values[0]
                elif verb in {'get', 'post', 'put', 'delete', 'patch', 'head', 'options'} and len(values) == 3:
                    url_arg = values[2]
                else:
                    return {'reason': 'dynamic or unsupported URL'}
                raw, _ = _resolve_url(url_arg, source, {}, constants=external_constants)
                location = _normalise_url(raw, True)
                return location if 'reason' in location else {
                    'method': vertx_methods[verb], 'client': 'Vertx.WebClient.' + verb, **location,
                }
        if verb in {'get', 'post', 'put', 'delete', 'head', 'options'} and re.search(rb'(?:jakarta|javax)\.ws\.rs\.client\.', source):
            receiver_node = node.child_by_field_name('object')
            target_calls = [item for item in (_walk_nodes(receiver_node) if receiver_node is not None else [])   # a bare `get(..)` has no receiver
                            if item.type == 'method_invocation'
                            and _text(item.child_by_field_name('name'), source) == 'target']
            target = target_calls[0] if len(target_calls) == 1 else None
            if target is not None:
                target_client = _text(target.child_by_field_name('object'), source).removeprefix('this.')
                if target_client in (bindings or {}).get('JaxRsClient', set()):
                    args = target.child_by_field_name('arguments')
                    values = args.named_children if args else []
                    arg = values[0].named_children[-1] if values and values[0].type == 'argument' and values[0].named_children else values[0] if values else None
                    raw, _ = _resolve_url(arg, source, {}, constants=external_constants)
                    location = _normalise_url(raw, True)
                    if 'reason' in location:
                        return location
                    return {'method': verb.upper(), 'client': target_client + '.target', **location}
        connection = (bindings or {}).get('UrlConnections', {}).get(receiver.removeprefix('this.'))
        if (receiver.removeprefix('this.') in (bindings or {}).get('HttpURLConnection', set())
                and verb in {'getResponseCode', 'getInputStream', 'connect', 'getOutputStream'}
                and connection is None):
            return {'reason': 'dynamic or unsupported URL'}
        if connection and connection.get('sink') == node.start_byte:
            if connection.get('method') is None:
                return {'reason': 'dynamic or unsupported method'}
            if connection.get('url') is None:
                return {'reason': 'dynamic or unsupported URL'}
            location = _normalise_url(connection['url'], True)
            if 'reason' in location:
                return location
            return {'method': connection['method'], 'client': receiver + '.' + verb, **location}
        if verb in {'send', 'sendAsync'} and receiver.removeprefix('this.') in (bindings or {}).get('HttpClient', set()):
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            request_name = _text(values[0], source) if values else ''
            request = (bindings or {}).get('JdkHttpRequests', {}).get(request_name)
            if request is None:
                return {'reason': 'dynamic or unsupported request object'}
            if 'method' not in request:
                return {'reason': request.get('reason') or 'dynamic or unsupported request object'}   # a builder the scanner could not read: `{'reason': ...}`
            return {'method': request['method'], 'client': receiver + '.' + verb, **{key: value for key, value in request.items() if key != 'method'}}
        apache_types = {'HttpGet': 'GET', 'HttpPost': 'POST', 'HttpPut': 'PUT', 'HttpPatch': 'PATCH',
                        'HttpDelete': 'DELETE', 'HttpHead': 'HEAD', 'HttpOptions': 'OPTIONS', 'HttpTrace': 'TRACE'}
        apache_clients = (bindings or {}).get('HttpClient', set()) | (bindings or {}).get('CloseableHttpClient', set())
        if (verb == 'execute' and receiver.removeprefix('this.') in apache_clients
                and (b'org.apache.http' in source or b'org.apache.hc' in source)):
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            request = values[0] if values else None
            if request is None:
                return {'reason': 'dynamic or unsupported request object'}
            type_node = request.child_by_field_name('type') if request.type == 'object_creation_expression' else None
            request_type = _text(type_node, source).split('.')[-1]
            method = apache_types.get(request_type)
            request_args = request.child_by_field_name('arguments') if request.type == 'object_creation_expression' else None
            request_values = request_args.named_children if request_args else []
            if method is None or not request_values:
                return {'reason': 'dynamic or unsupported request object'}
            raw, _ = _resolve_url(request_values[0], source, {}, constants=external_constants)
            location = _normalise_url(raw, True)
            if 'reason' in location:
                return location
            return {'method': method, 'client': receiver + '.execute', **location}
        if verb == 'uri':
            current, found_method = node.child_by_field_name('object'), None
            while current is not None and current.type == 'method_invocation':
                part = _text(current.child_by_field_name('name'), source)
                if part.lower() in {'get', 'post', 'put', 'patch', 'delete', 'head', 'options'}:
                    found_method = part.upper()
                elif part == 'method':
                    method_args = current.child_by_field_name('arguments')
                    values = method_args.named_children if method_args else []
                    method_text = _text(values[0], source) if values else ''
                    match = re.fullmatch(r'(?:org\.springframework\.http\.)?HttpMethod\.(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)', method_text)
                    found_method = match.group(1) if match else '?'
                current = current.child_by_field_name('object')
            base = _text(current, source).removeprefix('this.')
            clients = (bindings or {}).get('WebClient', set()) | (bindings or {}).get('RestClient', set())
            if base in clients and found_method:
                if found_method == '?':
                    return {'reason': 'dynamic or unsupported method'}
                method, name = found_method, base + '.' + found_method.lower()
                configured_bases = (bindings or {}).get('ClientBases', {})
                client_base = configured_bases.get(base)
                unknown_client_base = base in configured_bases and client_base is None
                args = node.child_by_field_name('arguments')
                arg = args.named_children[0] if args and args.named_children else None
            else:
                return None
        elif receiver.removeprefix('this.') in (bindings or {}).get('RestTemplate', set()):
            methods = {'getForObject':'GET', 'getForEntity':'GET', 'postForObject':'POST', 'postForEntity':'POST', 'postForLocation':'POST', 'put':'PUT', 'patchForObject':'PATCH', 'delete':'DELETE', 'headForHeaders':'HEAD', 'optionsForAllow':'OPTIONS'}
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            if verb == 'exchange':
                if len(values) < 2 or not re.fullmatch(r'(?:org\.springframework\.http\.)?HttpMethod\.(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)', _text(values[1], source)):
                    return {'reason': 'dynamic or unsupported method'}
                method = _text(values[1], source).rsplit('.', 1)[-1]
            elif verb in methods:
                method = methods[verb]
            else:
                return None
            arg = values[0] if values else None
            name = receiver + '.' + verb
            raw, _ = _resolve_url(arg, source, {}, constants=external_constants)
            rest_bases = (bindings or {}).get('ClientBases', {})
            client_base = rest_bases.get(receiver.removeprefix('this.'))
            if receiver.removeprefix('this.') in rest_bases and client_base is None:
                return {'reason': 'dynamic or unsupported URL'}
            if raw is not None and client_base and not re.match(r'^(?:[A-Za-z][A-Za-z0-9+.-]*:|//)', raw):
                raw = client_base.rstrip('/') + '/' + raw.lstrip('/')
            location = _normalise_url(raw, True)
            if 'reason' in location:
                return location
            if client_base:
                location['note'] = 'configured Spring client base URL is statically inferred; runtime binding is not verified'
            if location.get('note') != 'absolute URL origin not verified':
                location['note'] = location.get('note') or 'HTTP client binding or base URL is not statically verified'
            return {'method': method, 'client': name, **location}
        elif _text(node.child_by_field_name('name'), source) != 'build':
            return None
        if verb != 'uri':
            current = node.child_by_field_name('object')
            saw_builder, method = False, 'GET'
            while current is not None and current.type == 'method_invocation':
                part = _text(current.child_by_field_name('name'), source)
                receiver_node = current.child_by_field_name('object')
                args = current.child_by_field_name('arguments')
                values = args.named_children if args else []
                if part in _METHODS:
                    method = part
                elif part == 'method' and values:
                    raw_method = _literal(values[0], source)
                    method = raw_method.upper() if raw_method else None
                elif part in {'newBuilder', 'uri'} and (part != 'newBuilder' or _text(receiver_node, source) == 'HttpRequest'):
                    saw_builder = saw_builder or part == 'newBuilder'
                    candidate = values[0] if values else None
                    if candidate is not None and candidate.type == 'method_invocation' and _text(candidate.child_by_field_name('object'), source) == 'URI' and _text(candidate.child_by_field_name('name'), source) == 'create':
                        uri_args = candidate.child_by_field_name('arguments')
                        arg = uri_args.named_children[0] if uri_args and uri_args.named_children else None
                current = receiver_node
            if not saw_builder:
                return None
            if method not in _METHODS:
                return {'reason': 'dynamic or unsupported method'}
            name = 'HttpRequest.Builder'
    elif language == 'kotlin' and node.type in {'call_expression', 'binary_expression', 'navigation_expression'}:
        jdk_connection = (bindings or {}).get('kotlin_jdk_connections', {}).get(node.start_byte)
        if jdk_connection is not None:
            if 'reason' in jdk_connection:
                return jdk_connection
            location = _normalise_url(jdk_connection['url'], True)
            return location if 'reason' in location else {
                'method': jdk_connection['method'], 'client': jdk_connection['client'], **location,
            }
        if b'OkHttpClient' in source and node.type == 'call_expression':
            okhttp = _kotlin_okhttp_call(node, source, bindings)
            if okhttp is not None:
                return okhttp
        if b'io.ktor.client' not in source or not node.named_children:
            return None
        if node.type == 'navigation_expression':
            return None
        if node.type == 'binary_expression':
            # The Kotlin grammar sometimes parses a generic call without a
            # trailing lambda as comparison operators. Require the complete
            # recognizable call shape, not an arbitrary binary expression.
            generic = re.fullmatch(r'([A-Za-z_][\w.]*\.(?:get|post|put|patch|delete|head|options))\s*<[^<>\n]+>\s*\(\s*"[^"\n]*"\s*\)', _text(node, source))
            if not generic:
                return None
            function = generic.group(1)
            right = node.child_by_field_name('right')
            arg = right.named_children[0] if right and len(right.named_children) == 1 else None
        else:
            function = _text(node.named_children[0], source)
            values = next((c for c in node.named_children if c.type == 'value_arguments'), None)
            arg = values.named_children[0] if values and values.named_children else next((child for child in node.named_children if child.type in {'annotated_lambda', 'lambda_literal'}), None)
            if arg and arg.type == 'value_argument':
                arg = arg.named_children[-1] if arg.named_children else None
        match = re.fullmatch(r'([A-Za-z_][\w.]*)\.(get|post|put|patch|delete|head|options|request)', function)
        if not match:
            return None
        name, method = function, match.group(2).upper()
        if method == 'REQUEST':
            parent = node.parent
            configured = []
            method_nodes = _walk_nodes(arg) if arg is not None and arg.type in {'annotated_lambda', 'lambda_literal'} else (
                _walk_nodes(parent) if parent and parent.type == 'call_expression' and parent.named_children[0] == node else ())
            for item in method_nodes:
                if item.type == 'assignment' and _text(item.child_by_field_name('left'), source) == 'method':
                    value = _text(item.child_by_field_name('right'), source)
                    verb = re.fullmatch(r'HttpMethod\.(Get|Post|Put|Patch|Delete|Head|Options|Trace|Connect)', value)
                    configured.append(verb.group(1).upper() if verb else None)
            if not configured or len(set(configured)) != 1 or configured[0] not in _METHODS:
                return {'reason': 'dynamic or unsupported method'}
            method = configured[0]
        if arg is not None and arg.type in {'annotated_lambda', 'lambda_literal'}:
            url_calls = [item for item in _walk_nodes(arg) if item.type == 'call_expression'
                         and _text(item.named_children[0], source).split('.')[-1] == 'url']
            if len(url_calls) != 1:
                return {'reason': 'dynamic or unsupported URL'}
            url_values = next((child for child in url_calls[0].named_children if child.type == 'value_arguments'), None)
            url_args = url_values.named_children if url_values else []
            if url_args:
                arg = url_args[0].named_children[-1] if url_args[0].named_children else url_args[0]
            else:
                builder = next((item for item in _walk_nodes(url_calls[0]) if item.type == 'lambda_literal'), None)
                if builder is None:
                    return {'reason': 'dynamic or unsupported URL'}
                path_values = []
                base_values, appended_segments = [], []
                for item in _walk_nodes(builder):
                    if item.type == 'assignment' and _text(item.child_by_field_name('left'), source) in {'encodedPath', 'path'}:
                        value, _ = _resolve_url(item.child_by_field_name('right'), source, {}, constants=external_constants)
                        if value is None:
                            return {'reason': 'dynamic or unsupported URL'}
                        path_values.append(value)
                    if item.type == 'call_expression' and item.named_children:
                        call_name = _text(item.named_children[0], source).split('.')[-1]
                        arguments = next((child for child in item.named_children if child.type == 'value_arguments'), None)
                        values = arguments.named_children if arguments else []
                        values = [value.named_children[-1] if value.named_children else value for value in values]
                        if call_name == 'takeFrom' and values:
                            value, _ = _resolve_url(values[0], source, {}, constants=external_constants)
                            if value is not None:
                                base_values.append(value)
                        elif call_name == 'appendPathSegments' and values:
                            for value in values:
                                segment, _ = _resolve_url(value, source, {}, constants=external_constants)
                                appended_segments.append(segment if segment is not None else '{param}')
                if appended_segments and len(base_values) <= 1 and len(path_values) <= 1:
                    base = base_values[0] if base_values else (path_values[0] if path_values else '')
                    relative = '/'.join(segment.strip('/') for segment in appended_segments)
                    raw = urljoin(base.rstrip('/') + '/', relative) if base else '/' + relative
                elif len(path_values) == 1 and not base_values and not appended_segments:
                    raw = path_values[0]
                else:
                    return {'reason': 'dynamic or unsupported URL'}
                location = _normalise_url(raw, True)
                return location if 'reason' in location else {'method': method, 'client': name, **location}
        raw, _ = _resolve_url(arg, source, {}, constants=external_constants)
        if raw is None:
            raw = _literal(arg, source)
        if match.group(1) in (bindings or {}).get('ktor_client_bases', {}):
            base = (bindings or {})['ktor_client_bases'][match.group(1)]
            if base is None and raw is not None and not re.match(r'^(?:[A-Za-z][A-Za-z0-9+.-]*:|//)', raw):
                return {'reason': 'dynamic or unsupported URL'}
            if base and raw is not None and not re.match(r'^(?:[A-Za-z][A-Za-z0-9+.-]*:|//)', raw):
                raw = urljoin(base.rstrip('/') + '/', raw)
        location = _normalise_url(raw, True)
        return location if 'reason' in location else {'method': method, 'client': name, **location}
    elif language == 'swift' and node.type == 'call_expression':
        alamofire = _swift_alamofire_call(node, source, external_constants)
        if alamofire is not None:
            return alamofire
        if not node.named_children or _text(node.named_children[0], source) not in {'URLSession.shared.data', 'URLSession.shared.dataTask'}:
            return None
        if node.start_byte in (bindings or {}):
            return bindings[node.start_byte]
        name, method = _text(node.named_children[0], source), 'GET'
        stack = list(node.named_children[1:])
        while stack:
            item = stack.pop()
            if item.type == 'call_expression' and item.named_children and _text(item.named_children[0], source) == 'URL':
                for candidate in item.named_children:
                    queue = [candidate]
                    while queue:
                        value = queue.pop()
                        if value.type == 'line_string_literal':
                            arg = value
                            break
                        queue.extend(value.named_children)
                    if arg is not None:
                        break
            if arg is not None:
                break
            stack.extend(item.named_children)
    elif language in {'c', 'cpp'} and node.type == 'call_expression':
        function = _text(node.child_by_field_name('function'), source)
        if language == 'cpp':
            cpr_method = re.fullmatch(r'cpr::(Get|Post|Put|Patch|Delete|Head|Options)', function)
            if cpr_method:
                args = node.child_by_field_name('arguments')
                values = args.named_children if args else []
                url = values[0] if values else None
                raw = None
                if url is not None and url.type == 'compound_literal_expression':
                    type_node = url.named_children[0] if url.named_children else None
                    initializer = url.named_children[-1] if len(url.named_children) > 1 else None
                    if _text(type_node, source) == 'cpr::Url' and initializer and initializer.type == 'initializer_list' and len(initializer.named_children) == 1:
                        raw = _resolve_url(initializer.named_children[0], source, {}, constants=external_constants)[0]
                elif url is not None and url.type == 'call_expression':
                    constructor = url.child_by_field_name('function')
                    constructor_args = url.child_by_field_name('arguments')
                    url_values = constructor_args.named_children if constructor_args else []
                    if _text(constructor, source) == 'cpr::Url' and len(url_values) == 1:
                        raw = _resolve_url(url_values[0], source, {}, constants=external_constants)[0]
                location = _normalise_url(raw, True)
                if 'reason' in location:
                    return location
                return {'method': cpr_method.group(1).upper(), 'client': function, **location}
            match = re.fullmatch(r'([A-Za-z_]\w*)\.(Get|Post|Put|Patch|Delete|Head|Options)', function)
            if match and match.group(1) in (bindings or {}).get('httplib_clients', set()):
                args = node.child_by_field_name('arguments')
                values = args.named_children if args else []
                raw = _resolve_url(values[0], source, {}, constants=external_constants)[0] if values else None
                location = _normalise_url(raw, True)
                if 'reason' in location:
                    return location
                return {'method': match.group(2).upper(), 'client': function, **location}
            curl_bindings = (bindings or {}).get('curl', {})
        else:
            curl_bindings = bindings or {}
        if function != 'curl_easy_setopt':
            return None
        args = node.child_by_field_name('arguments')
        values = args.named_children if args else []
        if len(values) < 3 or _text(values[1], source) != 'CURLOPT_URL':
            return None
        if node.start_byte in curl_bindings:
            return curl_bindings[node.start_byte]
        return {'reason': 'HTTP method configured separately'}
    elif language == 'csharp' and node.type == 'invocation_expression':
        webrequest = (bindings or {}).get('http_webrequest_calls', {}).get(node.start_byte)
        if webrequest is not None:
            if 'reason' in webrequest:
                return webrequest
            location = _normalise_url(webrequest['url'], True)
            return location if 'reason' in location else {
                'method': webrequest['method'], 'client': webrequest['client'], **location,
            }
        function = _text(node.child_by_field_name('function'), source)
        function = re.sub(r'<[^<>]*>', '', function)
        if b'Flurl.Http' in source:
            member = node.child_by_field_name('function')
            method_node = member.child_by_field_name('name') if member else None
            url_node = member.child_by_field_name('expression') if member else None
            flurl_method = _text(method_node, source)
            flurl_verbs = {
                'GetAsync': 'GET', 'GetJsonAsync': 'GET', 'GetStringAsync': 'GET', 'GetBytesAsync': 'GET',
                'PostAsync': 'POST', 'PostJsonAsync': 'POST', 'PostUrlEncodedAsync': 'POST',
                'PutAsync': 'PUT', 'PutJsonAsync': 'PUT', 'PatchAsync': 'PATCH', 'PatchJsonAsync': 'PATCH',
                'DeleteAsync': 'DELETE', 'HeadAsync': 'HEAD',
            }
            if flurl_method in flurl_verbs and url_node is not None:
                location = _normalise_url(_literal(url_node, source), True)
                return location if 'reason' in location else {
                    'method': flurl_verbs[flurl_method], 'client': 'Flurl.' + flurl_method, **location,
                }
        webclient = re.fullmatch(r'(?:this\.)?([A-Za-z_]\w*)\.(DownloadString|DownloadData|DownloadFile|UploadString|UploadData|UploadFile|UploadValues)', function)
        if webclient and webclient.group(1) in (bindings or {}).get('web_clients', set()):
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            method = 'GET' if webclient.group(2).startswith('Download') else 'POST'
            if method == 'POST' and len(values) > 2:
                method_arg = values[1].named_children[-1] if values[1].named_children else values[1]
                method_value = _literal(method_arg, source)
                method = method_value.upper() if method_value and method_value.upper() in _METHODS else None
            if method not in _METHODS:
                return {'reason': 'dynamic or unsupported method'}
            url_arg = values[0].named_children[-1] if values and values[0].named_children else values[0] if values else None
            location = _normalise_url(_literal(url_arg, source) if url_arg else None, True)
            return location if 'reason' in location else {'method': method, 'client': function, **location}
        restsharp = re.fullmatch(r'(?:this\.)?([A-Za-z_]\w*)\.(Execute|ExecuteAsync)', function)
        if restsharp and restsharp.group(1) in (bindings or {}).get('restsharp_clients', set()):
            request = _csharp_request_object(node, source)
            record = _csharp_restsharp_request(request, source)
            if record is None:
                return {'reason': 'dynamic or unsupported request object'}
            location = _normalise_url(_literal(record['url'], source), True)
            return location if 'reason' in location else {'method': record['method'], 'client': function, **location}
        match = re.fullmatch(
            r'(?:this\.)?([A-Za-z_][\w]*)\.'
            r'(GetAsync|GetStringAsync|GetByteArrayAsync|GetStreamAsync|GetFromJsonAsync|GetFromJsonAsAsyncEnumerable|'
            r'PostAsync|PostAsJsonAsync|PutAsync|PutAsJsonAsync|PatchAsync|PatchAsJsonAsync|'
            r'DeleteAsync|DeleteFromJsonAsync|SendAsync|Send)', function)
        if not match or match.group(1) not in (bindings or {}).get('http_clients', set()):
            return None
        name = function
        if match.group(2) in {'Send', 'SendAsync'}:
            request = _csharp_request_object(node, source)
            if request is None or _text(request.child_by_field_name('type'), source).split('.')[-1] != 'HttpRequestMessage':
                return {'reason': 'dynamic or unsupported request object'}
            args = request.child_by_field_name('arguments')
            values = args.named_children if args else []
            if len(values) < 2:
                return {'reason': 'dynamic or unsupported request object'}
            method_arg = values[0].named_children[-1] if values[0].named_children else None
            verb = re.fullmatch(r'(?:System\.Net\.Http\.)?HttpMethod\.(Get|Post|Put|Patch|Delete|Head|Options|Trace|Connect)', _text(method_arg, source))
            if not verb:
                return {'reason': 'dynamic or unsupported method'}
            method = verb.group(1).upper()
            arg = values[1]
        else:
            method = next((verb for prefix, verb in (('Get','GET'),('Post','POST'),('Put','PUT'),('Patch','PATCH'),('Delete','DELETE')) if match.group(2).startswith(prefix)), None)
            args = node.child_by_field_name('arguments')
            arg = args.named_children[0] if args and args.named_children else None
    else:
        return None
    if method not in _METHODS:
        return {'reason': 'dynamic or unsupported method'}
    if arg is not None and arg.type in {'argument', 'value_argument'} and len(arg.named_children) == 1:
        arg = arg.named_children[0]
    raw = _resolve_csharp_url(arg, source, bindings, external_constants, node.start_byte) if language == 'csharp' else _resolve_url(arg, source, {}, constants=external_constants)[0]
    if raw is None:
        raw = _literal(arg, source)
    if language == 'csharp':
        client_base = (bindings or {}).get('http_client_bases', {}).get(match.group(1))
        unknown_client_base = match.group(1) in (bindings or {}).get('http_client_base_unknown', set())
    if unknown_client_base and raw is not None and not re.match(r'^(?:[A-Za-z][A-Za-z0-9+.-]*:|//)', raw):
        return {'reason': 'dynamic or unsupported URL'}
    if raw is not None and client_base and not re.match(r'^(?:[A-Za-z][A-Za-z0-9+.-]*:|//)', raw):
        if language in {'java', 'ruby', 'php'}:
            raw = client_base.rstrip('/') + '/' + raw.lstrip('/')
        else:
            raw = urljoin(client_base, raw)
    location = _normalise_url(raw, True)
    if 'reason' in location:
        return location
    if client_base:
        if language in {'java', 'ruby', 'php'}:
            location['note'] = 'configured client base URL is statically inferred; runtime binding is not verified'
            if language == 'php':
                location['note'] = 'configured PHP client base URL is statically inferred; runtime binding is not verified'
        else:
            location['note'] = 'configured HttpClient BaseAddress is statically inferred; runtime binding is not verified'
    elif location.get('note') != 'absolute URL origin not verified':
        location['note'] = 'HTTP client binding or base URL is not statically verified'
    return {'method': method, 'client': name, **location}


def _python_urllib_request(node, source, bindings):
    args = node.child_by_field_name('arguments')
    values = args.named_children if args else []
    if not values:
        return {'reason': 'dynamic or unsupported URL'}
    target = values[0]
    record = None
    if target.type == 'identifier':
        record = (bindings or {}).get('__urllib_requests__', {}).get(_text(target, source))
    elif target.type == 'call' and _text(target.child_by_field_name('function'), source) in (bindings or {}).get('__urllib_request_aliases__', set()):
        request_args = target.child_by_field_name('arguments')
        request_values = request_args.named_children if request_args else []
        url_node = request_values[0] if request_values else None
        method = 'GET'
        for value in request_values:
            if value.type == 'keyword_argument' and _text(value.child_by_field_name('name'), source) == 'method':
                raw_method = _literal(value.child_by_field_name('value'), source)
                method = raw_method.upper() if raw_method else None
        record = {'method': method, 'url': url_node}
    if record is not None:
        if record['method'] not in _METHODS:
            return {'reason': 'dynamic or unsupported method'}
        return {'method': record['method'], 'url': record['url']}
    method = 'POST' if len(values) > 1 and values[1].type != 'none' else 'GET'
    return {'method': method, 'url': target}


def _python_request_arguments(args, source, verb):
    positional, keywords = [], {}
    for arg in args:
        if arg.type == 'comment':
            continue
        if arg.type == 'keyword_argument':
            key = _text(arg.child_by_field_name('name'), source)
            if key in keywords:
                return None, None
            keywords[key] = arg.child_by_field_name('value')
        elif arg.type == 'list_splat':
            return (None if verb == 'request' else verb.upper()), None
        elif arg.type != 'dictionary_splat':
            positional.append(arg)
    if verb == 'request':
        method_node = positional[0] if positional else keywords.get('method')
        literal = _literal(method_node, source)
        method, url_pos = literal.upper() if literal else None, 1
        if method not in _METHODS:
            method = None  # never keep arbitrary text: it can be a URL with a token
    else:
        method, url_pos = verb.upper(), 0
    url = positional[url_pos] if len(positional) > url_pos else keywords.get('url')
    return method, url


def _extract(node, source, language, bindings=None, wrappers=None, external_constants=None):
    function = node.child_by_field_name('function')
    arguments = node.child_by_field_name('arguments')
    if not function or not arguments:
        return None
    name = _text(function, source)
    if language in {'javascript', 'typescript'} and _rtk_builder(node, source, name):
        return _rtk_request(node, source)
    args = arguments.named_children
    if language in {'javascript', 'typescript'}:
        wretch = _wretch_request(node, source, bindings, external_constants)
        if wretch is not None:
            return wretch
    if not args:
        return None
    method, url_index, client_base, alias_inferred = None, 0, '', False
    unknown_client_base = False
    python_aiohttp_base = False
    arg_override = None
    wrapper_concat = False
    if language in {'javascript', 'typescript'}:
        if name in (bindings or {}).get('__undici_requests__', set()):
            if not args:
                return {'reason': 'dynamic or unsupported URL'}
            method = _method_option(args[1] if len(args) > 1 else None, source)
            if method not in _METHODS:
                return {'reason': 'dynamic or unsupported method'}
            arg = args[0]
            name = 'undici.request'
            alias_inferred = True
        elif name in (bindings or {}).get('__ofetch_clients__', set()):
            if not args:
                return {'reason': 'dynamic or unsupported URL'}
            method = _method_option(args[1] if len(args) > 1 else None, source)
            if method not in _METHODS:
                return {'reason': 'dynamic or unsupported method'}
            arg = args[0]
            base = (bindings or {}).get(name, '')
            raw, inferred = _resolve_url(arg, source, _class_fields(node), constants=external_constants)
            if raw is None:
                return {'reason': 'dynamic or unsupported URL'}
            if base is None and not (raw.startswith('//') or re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:', raw)):
                return {'reason': 'dynamic or unsupported URL'}
            inferred = inferred or base is not None
            if base and not (raw.startswith('//') or re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:', raw)):
                raw = base.rstrip('/') + '/' + raw.lstrip('/')
            location = _normalise_url(raw, inferred)
            if 'reason' in location:
                return location
            if base is None:
                location['note'] = 'HTTP client base URL not statically resolved'
            return {'method': method, 'client': name, **location}
        elif name in (wrappers or {}):
            method, client_base = wrappers[name]
            alias_inferred = True
            wrapper_concat = True
        elif name == 'fetch' or name in (bindings or {}).get('__fetch_clients__', set()):
            method = _method_option(args[1] if len(args) > 1 else None, source)
            alias_inferred = name != 'fetch'
        elif args[0].type == 'object' and (name == 'axios' or (name.endswith('.request') and name[:-8] in (bindings or {}))):
            method = _method_option(args[0], source)
            url = _object_value(args[0], source, 'url')
            if method not in _METHODS:
                return {'reason': 'dynamic or unsupported method'}
            receiver = 'axios' if name == 'axios' else name[:-8]
            base = (bindings or {}).get(receiver, '')
            override = _object_value(args[0], source, 'baseURL')
            if override is not None:
                base = _literal(override, source)
            raw, inferred = _resolve_url(url, source, _class_fields(node), constants=external_constants)
            inferred = inferred or receiver != 'axios' or base is None
            if raw is not None and base and not (raw.startswith('//') or re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:', raw)):
                raw = base.rstrip('/') + '/' + raw.lstrip('/')
            location = _normalise_url(raw, inferred)
            if 'reason' in location:
                return location
            if base is None and location['note'] != 'absolute URL origin not verified':
                location['note'] = 'HTTP client base URL not statically resolved'
            return {'method': method, 'client': name, **location}
        else:
            match = re.fullmatch(r'(.+)\.(get|post|put|patch|delete|del|head|options)', name)
            if not match:
                return None
            receiver = match.group(1)
            if receiver in (bindings or {}):
                client_base = bindings[receiver]
                alias_inferred = receiver != 'axios'
            elif receiver not in {'this.http', 'httpClient'} and receiver not in _angular_receivers(node, source):
                return None
            method = 'DELETE' if match.group(2) == 'del' else match.group(2).upper()
    elif language == 'python':
        function_node = node.child_by_field_name('function')
        imported = (bindings or {}).get('__direct_http_imports__', {}).get(tuple(function_node.start_point)) if function_node and function_node.type == 'identifier' else None
        if imported is not None and imported[1] in VERBS:
            method, arg_override = _python_request_arguments(args, source, imported[1])
            if arg_override is None:
                return {'reason': 'dynamic or unsupported URL', 'method': method, 'client': name}
            alias_inferred = True
        elif name in (wrappers or {}) and name != '__suppressed_calls__':
            method, url_index = wrappers[name]
            if url_index >= len(args):
                return {'reason': 'dynamic or unsupported URL'}
            arg_override = args[url_index]
            alias_inferred = True
        elif name in (bindings or {}).get('__urllib_urlopen_aliases__', set()):
            request = _python_urllib_request(node, source, bindings)
            if 'reason' in request:
                return request
            method, arg_override = request['method'], request['url']
            alias_inferred = True
            name = 'urllib.request.urlopen'
        else:
            tornado = re.fullmatch(r'([A-Za-z_]\w*)\.fetch', name)
            if tornado and tornado.group(1) in (bindings or {}).get('__tornado_clients__', set()):
                receiver = tornado.group(1)
                method = 'GET'
                for item in args:
                    if item.type == 'keyword_argument' and _text(item.child_by_field_name('name'), source) == 'method':
                        raw_method = _literal(item.child_by_field_name('value'), source)
                        method = raw_method.upper() if raw_method else None
                if method not in _METHODS:
                    return {'reason': 'dynamic or unsupported method'}
                name = receiver + '.fetch'
            else:
                match = re.fullmatch(r'([A-Za-z_][\w]*)\.(get|post|put|patch|delete|head|options|request)', name)
                if not match:
                    return None
                receiver = match.group(1)
                if receiver not in (bindings or {}):
                    if not _python_httpx_typed_parameter(node, source, bindings, receiver):
                        return None
                    client_base = ''
                    alias_inferred = True
                else:
                    scoped = bindings.get('__scoped_clients__', {})
                    scope = binding_scope(node, receiver, bindings.get('__scopes__', {}))
                    if (scope, receiver) in scoped:
                        client_base, python_aiohttp_base = scoped[scope, receiver]
                    elif any(known == receiver for _, known in scoped):
                        # The client of that name belongs to another scope.
                        if not _python_httpx_typed_parameter(node, source, bindings, receiver):
                            return None
                        client_base = ''
                    else:
                        client_base = bindings[receiver]
                    alias_inferred = receiver not in {'requests', 'httpx', 'aiohttp'}
                method, arg_override = _python_request_arguments(args, source, match.group(2))
                if arg_override is None:
                    return {'reason': 'dynamic or unsupported URL', 'method': method, 'client': name}
    elif language == 'go':
        resty_match = re.fullmatch(r'(.+)\.R\(\)\.(Get|Post|Put|Patch|Delete|Head|Options|Trace|Connect|Execute)', name)
        if resty_match:
            receiver, operation = resty_match.groups()
            aliases = (bindings or {}).get('resty_aliases', set())
            if receiver not in (bindings or {}).get('resty_clients', set()) and not any(receiver == alias + '.New()' for alias in aliases):
                return None
            client_base = (bindings or {}).get('resty_base_urls', {}).get(receiver, '')
            unknown_client_base = receiver in (bindings or {}).get('resty_unknown_bases', set())
            alias_inferred = True
            if operation == 'Execute':
                method_value = _literal(args[0], source) if args else None
                method = method_value.upper() if method_value else None
                url_index = 1
                if len(args) < 2:
                    return {'reason': 'dynamic or unsupported URL'}
            else:
                method = operation.upper()
        else:
            fasthttp_match = re.fullmatch(r'([A-Za-z_]\w*)\.(Get|Post|Put|Patch|Delete|Head|Options)', name)
            if fasthttp_match and fasthttp_match.group(1) in (bindings or {}).get('fasthttp_aliases', set()):
                method = fasthttp_match.group(2).upper()
                url_index = 1  # fasthttp verbs take the response buffer before the URL
                alias_inferred = fasthttp_match.group(1) != 'fasthttp'
            package_call = re.fullmatch(r'([A-Za-z_]\w*)\.(Get|Post|Head|NewRequest|NewRequestWithContext)', name)
            valid_packages = (bindings or {}).get('aliases', {'http'}) | (bindings or {}).get('retryable_aliases', set())
            package = package_call.group(1) if package_call and package_call.group(1) in valid_packages else None
            if method:
                pass
            elif package and package_call.group(2) in {'Get', 'Post', 'Head'}:
                method = package_call.group(2).upper()
                alias_inferred = package != 'http'
            elif package:
                offset = 1 if name.endswith('WithContext') else 0
                if len(args) < offset + 2:
                    return None
                method_value = _literal(args[offset], source)
                method_name = _text(args[offset], source)
                constant = re.fullmatch(re.escape(package) + r'\.Method(Get|Post|Put|Patch|Delete|Head|Options|Trace|Connect)', method_name)
                locally_resolved = (bindings or {}).get('constants', {}).get(method_name)
                method = (method_value or 'GET').upper() if method_value is not None else constant.group(1).upper() if constant else locally_resolved.upper() if locally_resolved is not None else None
                url_index = offset + 1
                alias_inferred = package != 'http' or locally_resolved is not None
            else:
                match = re.fullmatch(r'([A-Za-z_][A-Za-z0-9_]*)\.(Get|Post|Head)', name)
                if not match or match.group(1) not in (bindings or {}).get('clients', set()):
                    return None
                method = match.group(2).upper()
                alias_inferred = True
    if method not in _METHODS:
        reason = {'reason': 'dynamic or unsupported method'}
        if language == 'python':
            reason.update(method=None, client=name)
        return reason
    constants = dict(external_constants or {})
    if language == 'go':
        constants.update((bindings or {}).get('constants') or {})
    url_node = arg_override if arg_override is not None else args[url_index]
    raw, inferred = (_resolve_go_url(url_node, source, _class_fields(node), constants=constants)
                     if language == 'go' else _resolve_url(url_node, source, _class_fields(node), constants=constants))
    if language == 'go' and unknown_client_base and raw is not None and not re.match(
            r'^(?:[A-Za-z][A-Za-z0-9+.-]*:|//)', raw):
        return {'reason': 'dynamic or unsupported URL'}
    inferred = inferred or alias_inferred
    if raw is not None and client_base is None:
        inferred = True
    elif raw is not None and wrapper_concat:
        raw = client_base + raw
    elif raw is not None and client_base and not (raw.startswith('//') or re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:', raw)):
        if python_aiohttp_base:
            # aiohttp uses RFC 3986 joining, unlike HTTPX which appends even
            # leading-slash paths to its configured base path.
            try:
                raw = urljoin(client_base, raw)
            except ValueError:  # scanned source need not hold a valid URL
                return {'reason': 'dynamic or unsupported URL', 'method': method, 'client': name}
        else:
            raw = urljoin(client_base.rstrip('/') + '/', raw.lstrip('/')) if language == 'go' else client_base.rstrip('/') + '/' + raw.lstrip('/')
    location = _normalise_url(raw, inferred)
    if 'reason' in location:
        if language == 'python':
            location.update(method=method, client=name)
        return location
    if client_base is None and location['note'] != 'absolute URL origin not verified':
        location['note'] = 'HTTP client base URL not statically resolved'
    return {'method': method, 'client': name, **location}


def _optional_segments(template, shape):
    parts = [part for part in template.strip('/').split('/') if part]
    if len(parts) != len(shape.segments):
        return frozenset()
    return frozenset(i for i, part in enumerate(parts)
                     if re.fullmatch(r':\w+\?|\{\w+(?::\w+)?\?\}', part))


def _segment_compatible(value, segment, shape):
    if '{param}' not in value:
        return matches(type(shape)((segment,)), (value,))
    if value == '{param}':
        return True
    parts = value.lower().split('{param}')
    if segment[0] == 'lit':
        literal = segment[1]
        if not literal.startswith(parts[0]) or not literal.endswith(parts[-1]):
            return False
        start, end = len(parts[0]), len(literal) - len(parts[-1])
        for part in parts[1:-1]:
            found = literal.find(part, start, end)
            if found < 0:
                return False
            start = found + len(part)
        return start <= end
    if segment[0] == 'param' and segment[1] == 'int':
        return bool(re.fullmatch(r'-?\d*', parts[0])) and all(re.fullmatch(r'\d*', part) for part in parts[1:])
    # A patterned route may intersect the interpolated segment; retain as
    # inferred because the actual interpolation value is unknown.
    return True


def _compatible(path, shape, optional=frozenset()):
    segments = path_segments(path)
    if optional or any(segment[0] == 'rest' for segment in shape.segments[:-1]):
        # Track reachable client offsets rather than enumerating every
        # combination of optional route segments (exponential in their count).
        positions = {0}
        for index, segment in enumerate(shape.segments):
            if segment[0] == 'rest':
                if not positions:
                    return False
                # A wildcard can consume zero or more segments; subsequent
                # literal suffixes must still match. Union of all reachable
                # ranges is simply the range starting at the smallest offset.
                positions = set(range(min(positions), len(segments) + 1))
                continue
            following = set(positions) if index in optional else set()
            for pos in positions:
                if pos < len(segments) and _segment_compatible(segments[pos], segment, shape):
                    following.add(pos + 1)
            positions = following
            if not positions:
                return False
        return len(segments) in positions
    if not any('{param}' in value for value in segments):
        # Some frameworks let a terminal catch-all consume no segments.
        # Such results are always labeled inferred by the caller.
        return matches(shape, segments, strict_rest=False, strict_int=False)
    for index, segment in enumerate(shape.segments):
        if segment[0] == 'rest':
            return True
        if index >= len(segments):
            return False
        value = segments[index]
        if not _segment_compatible(value, segment, shape):
            return False
    return len(segments) == len(shape.segments)


class _FormParser(HTMLParser):
    def __init__(self, rel, text):
        super().__init__(convert_charrefs=True)
        self.rel = rel
        self.lines = text.splitlines()
        self.calls = []
        self.unresolved = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag not in {"form", "a"}:
            return
        keys = [key.lower() for key, _ in attrs]
        key = "action" if tag == "form" else "href"
        if keys.count(key) != 1 or (tag == "form" and keys.count("method") > 1):
            return
        fields = dict(attrs)
        if tag == "a" and "download" in fields:
            return
        action = fields.get(key) or ""
        method = (fields.get("method") or "GET").upper() if tag == "form" else "GET"
        action = action.split("#", 1)[0]
        path, _separator, query = action.partition("?")
        if method not in {"GET", "POST"} or not path.startswith("/") or path.startswith("//"):
            return
        line, column = self.getpos()
        column = len(self.lines[line - 1][:column].encode('utf-8')) + 1 if line <= len(self.lines) else column + 1
        template_pattern = re.compile(
            r'\$\{[^{}]+\}|\{\{[^{}]+\}\}|\{[^{}]+\}|<%=?[\s\S]*?%>|:[A-Za-z_][\w-]*')
        path, substitutions = template_pattern.subn('{param}', path)
        if any(char in path.replace('{param}', '') for char in "{}<>"):
            self.unresolved.append({"file": self.rel, "line": line, "column": column,
                                    "symbol": None, "reason": "dynamic or unsupported URL"})
            return
        path += _safe_query_suffix(query)
        if substitutions and not path.split('{param}', 1)[0].strip('/'):
            self.unresolved.append({"file": self.rel, "line": line, "column": column,
                                    "symbol": None, "reason": "dynamic or unsupported URL"})
            return
        self.calls.append({"method": method, "path": path, "client": "HTML form" if tag == "form" else "HTML link", "file": self.rel,
                           "line": line, "column": column, "symbol": None, "evidence_type": "static",
                           "source": "html.parser", "confidence": "inferred" if substitutions else "matched",
                           "note": "HTML path template contains dynamic values" if substitutions else None})


def _js_cross_file_wrappers(repo, source_files, external_constants):
    """Resolve direct exported JS/TS HTTP wrappers imported from local modules."""
    suffixes = ('.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.mts', '.cts')
    available = {path.relative_to(repo).as_posix(): path for path in source_files if path.suffix.lower() in suffixes}
    definitions, suppressed = {}, {}

    def parameter_name(params, source):
        if params is None or not params.named_children:
            return None
        first = params.named_children[0]
        if first.type == 'identifier':
            return _text(first, source)
        pattern = first.child_by_field_name('pattern')
        return _text(pattern, source) if pattern is not None and pattern.type == 'identifier' else None

    def direct_http_call(function, body, param, source):
        calls, pending = [], [body]
        while pending:
            node = pending.pop()
            if node is None:
                continue
            if node is not body and node.type in {'function_declaration', 'function_expression', 'arrow_function'}:
                continue
            pending.extend(node.named_children)
            if node.type != 'call_expression':
                continue
            callee = _text(node.child_by_field_name('function'), source)
            if callee == 'fetch':
                method = 'GET'
            else:
                match = re.fullmatch(r'(?:axios|apiClient)\.(get|post|put|patch|delete|head|options)', callee)
                if not match:
                    continue
                method = match.group(1).upper()
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            if callee == 'fetch' and len(values) != 1:
                continue
            target = values[0] if values else None
            if target is None or target.type != 'identifier' or _text(target, source) != param:
                continue
            calls.append((node, method))
        return calls[0] if len(calls) == 1 else None

    for rel, path in available.items():
        try:
            data = read_bytes_or_none(path)
        except OSError:
            data = None
        if data is None:
            continue
        grammar = _LANGUAGES[path.suffix.lower()][1]
        tree = Parser(grammar).parse(data)
        if tree.root_node.has_error:
            continue
        funcs, pending = [], [tree.root_node]
        while pending:
            node = pending.pop()
            pending.extend(node.named_children)
            if node.type == 'function_declaration':
                parent = node.parent
                if parent is not None and parent.type == 'export_statement':
                    name_node = node.child_by_field_name('name')
                    funcs.append((_text(name_node, data) if name_node else '',
                                  node.child_by_field_name('parameters'), node.child_by_field_name('body')))
            elif node.type == 'variable_declarator':
                declaration = node.parent
                export = declaration.parent if declaration is not None else None
                value = node.child_by_field_name('value')
                name_node = node.child_by_field_name('name')
                if (export is not None and export.type == 'export_statement' and value is not None
                        and value.type in {'arrow_function', 'function_expression'}):
                    funcs.append((_text(name_node, data) if name_node else '',
                                  value.child_by_field_name('parameters') or value.child_by_field_name('parameter'),
                                  value.child_by_field_name('body')))
        found, conflicts = {}, set()
        for name, params, body in funcs:
            param = parameter_name(params, data)
            if not name or not param:
                continue
            match = direct_http_call(name, body, param, data)
            if match is None:
                continue
            call, method = match
            if name in found:
                conflicts.add(name)
                continue
            found[name] = (method, 0, call.start_byte)
        for name in conflicts:
            found.pop(name, None)
        if found:
            definitions[rel] = found
            suppressed[rel] = {item[2] for item in found.values()}

    calls_by_file, suppressed_by_file, unresolved_by_file = {}, {}, {}
    for rel, path in available.items():
        try:
            data = read_bytes_or_none(path)
        except OSError:
            data = None
        if data is None:
            continue
        text = data.decode('utf-8', 'replace')
        imports = {}
        for match in _JS_NAMED_IMPORT.finditer(text):
            reference = match.group(3)
            if not reference.startswith('.'):
                continue
            base = _relative_reference(rel, reference)
            candidates = [base] if Path(base).suffix else [base + ext for ext in suffixes] + [f'{base}/index{ext}' for ext in suffixes]
            target_module = next((candidate for candidate in candidates if candidate in definitions), None)
            if target_module is None:
                continue
            for item in match.group(1).split(','):
                imported = re.fullmatch(r'\s*([A-Za-z_$][\w$]*)(?:\s+as\s+([A-Za-z_$][\w$]*))?\s*', item)
                if imported:
                    original, alias = imported.group(1), imported.group(2) or imported.group(1)
                    if original in definitions[target_module]:
                        imports[alias] = (target_module, original, definitions[target_module][original])
        if not imports:
            continue
        tree = Parser(_LANGUAGES[path.suffix.lower()][1]).parse(data)
        out, unresolved, suppressed_sites = [], [], set()
        for node in _walk_nodes(tree.root_node):
            if node.type != 'call_expression':
                continue
            callee = node.child_by_field_name('function')
            alias = _text(callee, data)
            if alias not in imports:
                continue
            module, original, (method, arg_index, _) = imports[alias]
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            target = values[arg_index] if len(values) > arg_index else None
            line, column = node.start_point.row + 1, node.start_point.column + 1
            suppressed_sites.add((rel, line, column))
            raw, _ = _resolve_url(target, data, {}, constants=external_constants.get(rel, {}))
            location = _normalise_url(raw, True)
            if 'reason' in location:
                unresolved.append({'file': rel, 'line': line, 'column': column,
                                   'reason': 'dynamic or unsupported URL', 'client': f'{alias} (local HTTP wrapper)'})
                continue
            out.append({'method': method, 'path': location['path'], 'client': f'{alias} (local HTTP wrapper)',
                        'file': rel, 'line': line, 'column': column, 'symbol': None,
                        'evidence_type': 'static', 'source': 'tree-sitter', 'confidence': 'inferred',
                        'note': 'local HTTP wrapper and call-site URL are statically matched'})
        if out:
            calls_by_file[rel] = out
        if unresolved:
            unresolved_by_file[rel] = unresolved
        if suppressed_sites:
            suppressed_by_file[rel] = suppressed_sites
    return calls_by_file, suppressed, suppressed_by_file, unresolved_by_file


def _go_cross_file_wrappers(repo, source_files, external_constants):
    """Resolve direct net/http wrappers across local Go packages and files."""
    go_paths = {path.relative_to(repo).as_posix(): path for path in source_files if path.suffix.lower() == '.go'}
    modules = {}
    roots = {repo}
    for path in go_paths.values():
        roots.update(parent for parent in path.parents if parent == repo or repo in parent.parents)
    for root in roots:
        manifest = root / 'go.mod'
        try:
            data = read_bytes_or_none(manifest)
        except OSError:
            data = None
        match = re.search(r'(?m)^\s*module\s+([^\s]+)', data.decode('utf-8', 'replace')) if data else None
        if match:
            modules[root] = match.group(1)

    package_by_file, source_by_file, wrappers, wrapper_owners, wrapper_conflicts = {}, {}, {}, {}, set()
    suppressed_offsets = {}
    for rel, path in go_paths.items():
        try:
            data = read_bytes_or_none(path)
        except OSError:
            data = None
        if data is None:
            continue
        tree = Parser(_LANGUAGES['.go'][1]).parse(data)
        if tree.root_node.has_error:
            continue
        abs_path = repo / rel
        roots_for_file = [root for root in modules if root == abs_path or root in abs_path.parents]
        if not roots_for_file:
            continue
        root = max(roots_for_file, key=lambda item: len(item.parts))
        module_path = modules[root]
        subdir = abs_path.parent.relative_to(root).as_posix()
        package_path = module_path if subdir == '.' else module_path.rstrip('/') + '/' + subdir
        package_node = next((n for n in tree.root_node.named_children if n.type == 'package_clause'), None)
        package_name = _text(package_node.named_children[0], data) if package_node and package_node.named_children else ''
        package_by_file[rel] = (package_path, package_name)
        source_by_file[rel] = (data, tree)
        for function in (node for node in _walk_nodes(tree.root_node) if node.type == 'function_declaration'):
            name_node = function.child_by_field_name('name')
            params, body = function.child_by_field_name('parameters'), function.child_by_field_name('body')
            if name_node is None or params is None or body is None or not params.named_children:
                continue
            first_param = params.named_children[0]
            param_node = first_param.child_by_field_name('name')
            if param_node is None:
                continue
            param_name = _text(param_node, data)
            calls, pending = [], [body]
            while pending:
                node = pending.pop()
                if node is not body and node.type in {'function_declaration', 'func_literal'}:
                    continue
                pending.extend(node.named_children)
                if node.type != 'call_expression':
                    continue
                callee = _text(node.child_by_field_name('function'), data)
                match = re.fullmatch(r'http\.(Get|Post|Head)', callee)
                if not match:
                    continue
                arguments = node.child_by_field_name('arguments')
                values = arguments.named_children if arguments else []
                if values and values[0].type == 'identifier' and _text(values[0], data) == param_name:
                    method = match.group(1).upper()
                    calls.append((method, node.start_byte))
            if len(calls) != 1:
                continue
            name = _text(name_node, data)
            record = (calls[0][0], 0, calls[0][1])
            items = wrappers.setdefault(package_path, {})
            key = (package_path, name)
            if key in wrapper_conflicts:
                continue
            if name in items:
                items.pop(name, None)
                wrapper_owners.pop(key, None)
                wrapper_conflicts.add(key)
                continue
            items[name] = record
            wrapper_owners[key] = rel

    for package_path, package_wrappers in wrappers.items():
        for name, record in package_wrappers.items():
            owner = wrapper_owners.get((package_path, name))
            if owner:
                suppressed_offsets.setdefault(owner, set()).add(record[2])

    calls_by_file, suppressed_sites, unresolved_by_file = {}, {}, {}
    for rel, (data, tree) in source_by_file.items():
        package_path, _ = package_by_file[rel]
        imports = {}
        for match in re.finditer(r'''(?m)^\s*(?:import\s+)?(?:(\w+)\s+)?["']([^"']+)["']''', data.decode('utf-8', 'replace')):
            explicit, imported_path = match.groups()
            package = next((name for file, (path, name) in package_by_file.items() if path == imported_path and name), None)
            imports[explicit or package or imported_path.rsplit('/', 1)[-1]] = imported_path
        call_targets = {name: record for name, record in wrappers.get(package_path, {}).items()}
        for alias, imported_path in imports.items():
            for name, record in wrappers.get(imported_path, {}).items():
                call_targets[f'{alias}.{name}'] = record
        if not call_targets:
            continue
        out, unresolved, suppressed = [], [], set()
        for node in _walk_nodes(tree.root_node):
            if node.type != 'call_expression':
                continue
            callee = _text(node.child_by_field_name('function'), data)
            if callee not in call_targets:
                continue
            method, arg_index, _ = call_targets[callee]
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            target = values[arg_index] if len(values) > arg_index else None
            line, column = node.start_point.row + 1, node.start_point.column + 1
            suppressed.add((rel, line, column))
            raw, _ = _resolve_url(target, data, {}, constants=external_constants.get(rel, {}))
            location = _normalise_url(raw, True)
            if 'reason' in location:
                unresolved.append({'file': rel, 'line': line, 'column': column,
                                   'reason': 'dynamic or unsupported URL', 'client': f'{callee} (local HTTP wrapper)'})
                continue
            out.append({'method': method, 'path': location['path'], 'client': f'{callee} (local HTTP wrapper)',
                        'file': rel, 'line': line, 'column': column, 'symbol': None,
                        'evidence_type': 'static', 'source': 'tree-sitter', 'confidence': 'inferred',
                        'note': 'local Go HTTP wrapper and call-site URL are statically matched'})
        if out:
            calls_by_file[rel] = out
        if unresolved:
            unresolved_by_file[rel] = unresolved
        if suppressed:
            suppressed_sites[rel] = suppressed
    return calls_by_file, suppressed_offsets, suppressed_sites, unresolved_by_file


def _rust_cross_file_wrappers(repo, source_files, external_constants):
    """Resolve direct Rust HTTP wrappers imported from local crate modules."""
    rust_paths = {path.relative_to(repo).as_posix(): path for path in source_files if path.suffix.lower() == '.rs'}
    module_by_file, source_by_file, wrappers, owners, conflicts = {}, {}, {}, {}, set()
    suppressed_offsets = {}
    for rel, path in rust_paths.items():
        try:
            data = read_bytes_or_none(path)
        except OSError:
            data = None
        if data is None:
            continue
        tree = Parser(_LANGUAGES['.rs'][1]).parse(data)
        if tree.root_node.has_error:
            continue
        parts = list(Path(rel).with_suffix('').parts)
        src_index = max((i for i, part in enumerate(parts) if part == 'src'), default=-1)
        if src_index >= 0:
            parts = parts[src_index + 1:]
        if parts and parts[-1] in {'lib', 'main', 'mod'}:
            parts.pop()
        module = 'crate' + ('::' + '::'.join(parts) if parts else '')
        module_by_file[rel] = module
        source_by_file[rel] = (data, tree)
        for function in (node for node in _walk_nodes(tree.root_node) if node.type == 'function_item'):
            name_node = function.child_by_field_name('name')
            params, body = function.child_by_field_name('parameters'), function.child_by_field_name('body')
            if name_node is None or params is None or body is None or not params.named_children:
                continue
            first = params.named_children[0]
            pattern = first.child_by_field_name('pattern')
            if pattern is None or pattern.type != 'identifier':
                continue
            param_name = _text(pattern, data)
            calls, pending = [], [body]
            while pending:
                node = pending.pop()
                if node is not body and node.type in {'function_item', 'closure_expression'}:
                    continue
                pending.extend(node.named_children)
                if node.type != 'call_expression':
                    continue
                callee = _text(node.child_by_field_name('function'), data)
                match = re.fullmatch(r'(?:reqwest|ureq)::(get|post|put|patch|delete|head)', callee)
                if not match:
                    continue
                args = node.child_by_field_name('arguments')
                values = args.named_children if args else []
                if values and values[0].type == 'identifier' and _text(values[0], data) == param_name:
                    calls.append((match.group(1).upper(), node.start_byte))
            if len(calls) != 1:
                continue
            name = _text(name_node, data)
            key = (module, name)
            if key in conflicts:
                continue
            entries = wrappers.setdefault(module, {})
            if name in entries:
                entries.pop(name, None)
                owners.pop(key, None)
                conflicts.add(key)
                continue
            record = (calls[0][0], 0, calls[0][1])
            entries[name] = record
            owners[key] = rel

    for module, entries in wrappers.items():
        for name, record in entries.items():
            owner = owners.get((module, name))
            if owner:
                suppressed_offsets.setdefault(owner, set()).add(record[2])

    calls_by_file, suppressed_sites, unresolved_by_file = {}, {}, {}
    for rel, (data, tree) in source_by_file.items():
        imported = {}
        text = data.decode('utf-8', 'replace')
        for match in re.finditer(r'(?m)^\s*(?:pub\s+)?use\s+crate::([\w:]+)(?:\s+as\s+(\w+))?\s*;', text):
            path, alias = match.groups()
            module_path, separator, name = path.rpartition('::')
            target_module = 'crate' + ('::' + module_path if module_path else '')
            record = wrappers.get(target_module, {}).get(name)
            if record is not None:
                imported[alias or name] = record
                imported[path.replace('::', '::')] = record
        out, unresolved, suppressed = [], [], set()
        for node in _walk_nodes(tree.root_node):
            if node.type != 'call_expression':
                continue
            function = _text(node.child_by_field_name('function'), data)
            key = function.removeprefix('crate::')
            record = imported.get(function) or imported.get(key)
            if record is None:
                continue
            method, arg_index, _ = record
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            target = values[arg_index] if len(values) > arg_index else None
            line, column = node.start_point.row + 1, node.start_point.column + 1
            suppressed.add((rel, line, column))
            raw, _ = _resolve_url(target, data, {}, constants=external_constants.get(rel, {}))
            location = _normalise_url(raw, True)
            if 'reason' in location:
                unresolved.append({'file': rel, 'line': line, 'column': column,
                                   'reason': 'dynamic or unsupported URL', 'client': f'{function} (local HTTP wrapper)'})
                continue
            out.append({'method': method, 'path': location['path'], 'client': f'{function} (local HTTP wrapper)',
                        'file': rel, 'line': line, 'column': column, 'symbol': None,
                        'evidence_type': 'static', 'source': 'tree-sitter', 'confidence': 'inferred',
                        'note': 'local Rust HTTP wrapper and call-site URL are statically matched'})
        if out:
            calls_by_file[rel] = out
        if unresolved:
            unresolved_by_file[rel] = unresolved
        if suppressed:
            suppressed_sites[rel] = suppressed
    return calls_by_file, suppressed_offsets, suppressed_sites, unresolved_by_file


def _jvm_cross_file_wrappers(repo, source_files, external_constants):
    """Resolve simple Spring and Ktor URL-forwarding functions through local imports."""
    paths = {path.relative_to(repo).as_posix(): path for path in source_files
             if path.suffix.casefold() in {'.java', '.kt', '.kts'}}
    metadata, source_data, definitions, owners, conflicts = {}, {}, {}, {}, set()
    suppressed_offsets = {}
    for rel, path in paths.items():
        try:
            data = read_bytes_or_none(path)
        except OSError:
            data = None
        if data is None:
            continue
        language = 'java' if path.suffix.casefold() == '.java' else 'kotlin'
        grammar = _LANGUAGES[path.suffix.casefold()][1]
        tree = Parser(grammar).parse(data)
        if tree.root_node.has_error:
            continue
        text = data.decode('utf-8', 'replace')
        package_match = re.search(r'(?m)^\s*package\s+([A-Za-z_][\w.]*)', text)
        package = package_match.group(1) if package_match else ''
        class_name = path.stem
        metadata[rel] = (language, package, class_name)
        source_data[rel] = (data, tree)
        candidates = []
        if language == 'java':
            nodes = (n for n in _walk_nodes(tree.root_node) if n.type == 'method_declaration')
            for node in nodes:
                name_node = node.child_by_field_name('name')
                params, body = node.child_by_field_name('parameters'), node.child_by_field_name('body')
                if name_node is None or params is None or body is None:
                    continue
                method_name = _text(name_node, data)
                http_params = {}
                for param in params.named_children:
                    param_name, param_type = param.child_by_field_name('name'), param.child_by_field_name('type')
                    if param_name is not None and param_type is not None and _text(param_type, data).split('.')[-1] == 'String':
                        http_params[_text(param_name, data)] = 0
                if not http_params:
                    continue
                calls, pending = [], [body]
                while pending:
                    item = pending.pop()
                    if item is not body and item.type in {'method_declaration', 'lambda_expression'}:
                        continue
                    pending.extend(item.named_children)
                    if item.type != 'method_invocation':
                        continue
                    receiver = _text(item.child_by_field_name('object'), data)
                    method = _text(item.child_by_field_name('name'), data)
                    verb = {'getForObject': 'GET', 'getForEntity': 'GET', 'postForObject': 'POST',
                            'postForEntity': 'POST', 'put': 'PUT', 'delete': 'DELETE'}.get(method)
                    if verb is None:
                        continue
                    # A RestTemplate type in the signature anchors this as HTTP.
                    resttemplate = any(param.child_by_field_name('type') is not None
                                       and _text(param.child_by_field_name('type'), data).split('.')[-1] == 'RestTemplate'
                                       and _text(param.child_by_field_name('name'), data) == receiver
                                       for param in params.named_children)
                    if not resttemplate:
                        continue
                    args = item.child_by_field_name('arguments')
                    values = args.named_children if args else []
                    if values and values[0].type == 'identifier' and _text(values[0], data) in http_params:
                        calls.append((verb, 0, item.start_byte))
                if len(calls) == 1:
                    candidates.append((f'{package}.{class_name}.{method_name}'.strip('.'), calls[0]))
        else:
            nodes = (n for n in _walk_nodes(tree.root_node) if n.type == 'function_declaration')
            for node in nodes:
                name_node = node.child_by_field_name('name')
                params = next((child for child in node.named_children if child.type == 'function_value_parameters'), None)
                body = next((child for child in node.named_children if child.type == 'function_body'), None)
                if name_node is None or params is None or body is None:
                    continue
                function_name = _text(name_node, data)
                http_params = set()
                client_params = set()
                for param in params.named_children:
                    param_name = next((child for child in param.named_children if child.type == 'identifier'), None)
                    param_type = next((child for child in param.named_children if child.type in {'user_type', 'type_identifier'}), None)
                    if param_name is None or param_type is None:
                        continue
                    type_name = _text(param_type, data).split('.')[-1]
                    if type_name == 'String':
                        http_params.add(_text(param_name, data))
                    elif type_name == 'HttpClient':
                        client_params.add(_text(param_name, data))
                if not http_params or not client_params or b'io.ktor.client' not in data:
                    continue
                calls, pending = [], [body]
                while pending:
                    item = pending.pop()
                    pending.extend(item.named_children)
                    if item.type != 'call_expression':
                        continue
                    callee_node = item.child_by_field_name('function') or (item.named_children[0] if item.named_children else None)
                    callee = _text(callee_node, data)
                    match = re.fullmatch(r'([A-Za-z_]\w*)\.(get|post|put|patch|delete|head|options)', callee)
                    if not match or match.group(1) not in client_params:
                        continue
                    args = item.child_by_field_name('arguments') or next((child for child in item.named_children if child.type == 'value_arguments'), None)
                    values = args.named_children if args else []
                    if values and values[0].type == 'value_argument':
                        value = values[0].named_children[-1] if values[0].named_children else None
                    else:
                        value = values[0] if values else None
                    if value is not None and value.type == 'identifier' and _text(value, data) in http_params:
                        calls.append((match.group(2).upper(), 0, item.start_byte))
                if len(calls) == 1:
                    candidates.append((f'{package}.{function_name}'.strip('.'), calls[0]))
        for fqn, record in candidates:
            if fqn in conflicts:
                continue
            if fqn in definitions:
                previous_owner = owners.pop(fqn, None)
                if previous_owner:
                    suppressed_offsets.get(previous_owner, set()).discard(definitions[fqn][2])
                definitions.pop(fqn, None)
                conflicts.add(fqn)
                continue
            definitions[fqn] = record
            owners[fqn] = rel
            suppressed_offsets.setdefault(rel, set()).add(record[2])

    calls_by_file, suppressed_sites, unresolved_by_file = {}, {}, {}
    for rel, (data, tree) in source_data.items():
        language, package, class_name = metadata[rel]
        imports = {}
        if language == 'java':
            for match in re.finditer(r'(?m)^\s*import\s+(static\s+)?([A-Za-z_][\w.]*)\s*;', data.decode('utf-8', 'replace')):
                is_static, fqn = match.groups()
                if is_static:
                    function = fqn.rsplit('.', 1)[-1]
                    if fqn in definitions:
                        imports[function] = (fqn, definitions[fqn])
                else:
                    alias = fqn.rsplit('.', 1)[-1]
                    for target, record in definitions.items():
                        if target.startswith(fqn + '.'):
                            method = target[len(fqn) + 1:]
                            if '.' not in method:
                                imports[f'{alias}.{method}'] = (target, record)
        else:
            for match in re.finditer(r'(?m)^\s*import\s+([A-Za-z_][\w.]*)\s*(?:as\s+(\w+))?', data.decode('utf-8', 'replace')):
                fqn, alias = match.groups()
                if fqn in definitions:
                    imports[alias or fqn.rsplit('.', 1)[-1]] = (fqn, definitions[fqn])
        if not imports:
            continue
        out, unresolved, suppressed = [], [], set()
        for node in _walk_nodes(tree.root_node):
            if language == 'java' and node.type == 'method_invocation':
                function = _text(node.child_by_field_name('name'), data)
                receiver = _text(node.child_by_field_name('object'), data)
                key = f'{receiver}.{function}' if receiver else function
                args = node.child_by_field_name('arguments')
            elif language == 'kotlin' and node.type == 'call_expression':
                function_node = node.child_by_field_name('function') or (node.named_children[0] if node.named_children else None)
                function = _text(function_node, data)
                key = function
                args = node.child_by_field_name('arguments') or next((child for child in node.named_children if child.type == 'value_arguments'), None)
            else:
                continue
            if key not in imports:
                continue
            fqn, (method, arg_index, _) = imports[key]
            values = args.named_children if args else []
            value = values[arg_index] if len(values) > arg_index else None
            if language == 'kotlin' and value is not None and value.type == 'value_argument':
                value = value.named_children[-1] if value.named_children else None
            line, column = node.start_point.row + 1, node.start_point.column + 1
            suppressed.add((rel, line, column))
            raw, _ = _resolve_url(value, data, {}, constants=external_constants.get(rel, {}))
            location = _normalise_url(raw, True)
            if 'reason' in location:
                unresolved.append({'file': rel, 'line': line, 'column': column,
                                   'reason': 'dynamic or unsupported URL', 'client': f'{key} (local HTTP wrapper)'})
                continue
            out.append({'method': method, 'path': location['path'], 'client': f'{key} (local HTTP wrapper)',
                        'file': rel, 'line': line, 'column': column, 'symbol': None,
                        'evidence_type': 'static', 'source': 'tree-sitter', 'confidence': 'inferred',
                        'note': 'local JVM HTTP wrapper and call-site URL are statically matched'})
        if out:
            calls_by_file[rel] = out
        if unresolved:
            unresolved_by_file[rel] = unresolved
        if suppressed:
            suppressed_sites[rel] = suppressed
    return calls_by_file, suppressed_offsets, suppressed_sites, unresolved_by_file


def _ruby_cross_file_wrappers(repo, source_files, external_constants):
    """Resolve module methods forwarding URLs to recognizable Ruby HTTP libraries."""
    files = {path.relative_to(repo).as_posix(): path for path in source_files if path.suffix.lower() == '.rb'}
    definitions, owners, conflicts, sources, suppressed_offsets = {}, {}, set(), {}, {}
    for rel, path in files.items():
        try:
            data = read_bytes_or_none(path)
        except OSError:
            data = None
        if data is None:
            continue
        tree = Parser(_LANGUAGES['.rb'][1]).parse(data)
        if tree.root_node.has_error:
            continue
        text = data.decode('utf-8', 'replace')
        sources[rel] = (data, tree)
        libraries = set()
        if re.search(r"(?m)^\s*require\s+['\"]faraday['\"]", text): libraries.add('Faraday')
        if re.search(r"(?m)^\s*require\s+['\"]httparty['\"]", text): libraries.add('HTTParty')
        if re.search(r"(?m)^\s*require\s+['\"]rest-client['\"]", text): libraries.add('RestClient')
        if re.search(r"(?m)^\s*require\s+['\"]http['\"]", text): libraries.add('HTTP')
        if not libraries:
            continue
        modules = {}
        for node in _walk_nodes(tree.root_node):
            if node.type == 'module':
                name = next((c for c in node.named_children if c.type == 'constant'), None)
                if name is not None:
                    modules[node.start_byte] = _text(name, data)
        for node in _walk_nodes(tree.root_node):
            if node.type not in {'method', 'singleton_method'}:
                continue
            named = node.named_children
            name_node = next((c for c in named if c.type in {'identifier', 'constant'}), None)
            params = next((c for c in named if c.type == 'method_parameters'), None)
            body = next((c for c in named if c.type == 'body_statement'), None)
            if name_node is None or params is None or body is None:
                continue
            parameters = [c for c in params.named_children if c.type == 'identifier']
            if not parameters:
                continue
            url_param = _text(parameters[0], data)
            calls, pending = [], [body]
            while pending:
                child = pending.pop()
                if child is not body and child.type in {'method', 'singleton_method', 'block'}:
                    continue
                pending.extend(child.named_children)
                if child.type != 'call':
                    continue
                receiver = child.child_by_field_name('receiver')
                method = child.child_by_field_name('method')
                if receiver is None or method is None or _text(receiver, data) not in libraries:
                    continue
                verb = _text(method, data).lower()
                if verb not in {'get', 'post', 'put', 'patch', 'delete', 'head', 'options'}:
                    continue
                args = next((c for c in child.named_children if c.type == 'argument_list'), None)
                values = args.named_children if args else []
                if values and values[0].type == 'identifier' and _text(values[0], data) == url_param:
                    calls.append((verb.upper(), child.start_byte))
            if len(calls) != 1:
                continue
            module = next((name for offset, name in sorted(modules.items(), reverse=True) if offset < node.start_byte), '')
            fqn = f'{module}.{_text(name_node, data)}'.strip('.')
            key = (rel, fqn)
            if fqn in conflicts:
                continue
            if fqn in definitions:
                old_owner = owners.pop(fqn, None)
                if old_owner:
                    suppressed_offsets.get(old_owner, set()).discard(definitions[fqn][2])
                definitions.pop(fqn, None)
                conflicts.add(fqn)
                continue
            definitions[fqn] = (calls[0][0], 0, calls[0][1])
            owners[fqn] = rel
            suppressed_offsets.setdefault(rel, set()).add(calls[0][1])

    calls_by_file, suppressed_sites, unresolved_by_file = {}, {}, {}
    ruby_module_cache = {}
    for rel, (data, tree) in sources.items():
        text = data.decode('utf-8', 'replace')
        imported = {}
        for required, match in enumerate(re.finditer(r"(?m)^\s*require_relative\s+['\"]([^'\"]+)['\"]", text)):
            if required >= _MAX_RUBY_REQUIRES:
                break
            base = Path(_relative_reference(rel, match.group(1))).with_suffix('.rb').as_posix()
            if base not in files:
                continue
            if base not in ruby_module_cache:
                ruby_module_cache[base] = _ruby_module_name(files[base])
            module_match = ruby_module_cache[base]
            if not module_match:
                continue
            module = module_match.group(1)
            for fqn, record in definitions.items():
                if owners.get(fqn) == base and fqn.startswith(module + '.'):
                    imported[f'{module}.{fqn.split(".")[-1]}'] = record
                    imported[fqn.split('.')[-1]] = record
        if not imported:
            continue
        out, unresolved, suppressed = [], [], set()
        for node in _walk_nodes(tree.root_node):
            if node.type != 'call':
                continue
            method = node.child_by_field_name('method')
            receiver = node.child_by_field_name('receiver')
            key = (f'{_text(receiver, data)}.' if receiver is not None else '') + (_text(method, data) if method else '')
            record = imported.get(key)
            if record is None:
                continue
            args = next((c for c in node.named_children if c.type == 'argument_list'), None)
            values = args.named_children if args else []
            target = values[record[1]] if len(values) > record[1] else None
            line, column = node.start_point.row + 1, node.start_point.column + 1
            suppressed.add((rel, line, column))
            raw, _ = _resolve_url(target, data, {}, constants=external_constants.get(rel, {}))
            location = _normalise_url(raw, True)
            if 'reason' in location:
                unresolved.append({'file': rel, 'line': line, 'column': column,
                                   'reason': 'dynamic or unsupported URL', 'client': f'{key} (local HTTP wrapper)'})
                continue
            out.append({'method': record[0], 'path': location['path'], 'client': f'{key} (local HTTP wrapper)',
                        'file': rel, 'line': line, 'column': column, 'symbol': None,
                        'evidence_type': 'static', 'source': 'tree-sitter', 'confidence': 'inferred',
                        'note': 'local Ruby HTTP wrapper and call-site URL are statically matched'})
        if out: calls_by_file[rel] = out
        if unresolved: unresolved_by_file[rel] = unresolved
        if suppressed: suppressed_sites[rel] = suppressed
    return calls_by_file, suppressed_offsets, suppressed_sites, unresolved_by_file


def _php_cross_file_wrappers(repo, source_files, external_constants):
    """Resolve imported PHP functions forwarding URLs to typed HTTP clients."""
    files = {path.relative_to(repo).as_posix(): path for path in source_files if path.suffix.lower() == '.php'}
    sources, definitions, owners, conflicts, suppressed_offsets = {}, {}, {}, set(), {}
    for rel, path in files.items():
        try:
            data = read_bytes_or_none(path)
        except OSError:
            data = None
        if data is None:
            continue
        tree = Parser(_LANGUAGES['.php'][1]).parse(data)
        if tree.root_node.has_error:
            continue
        text = data.decode('utf-8', 'replace')
        namespace_match = re.search(r'(?m)^\s*namespace\s+([A-Za-z_\\][\w\\]*)\s*;', text)
        namespace = (namespace_match.group(1).strip('\\') if namespace_match else '').casefold()
        sources[rel] = (data, tree)
        known_guzzle = bool(re.search(r'(?m)^\s*use\s+GuzzleHttp\\Client\s*;', text, re.I))
        known_symfony = bool(re.search(r'(?m)^\s*use\s+Symfony\\Contracts\\HttpClient\\HttpClientInterface\s*;', text, re.I))
        if not (known_guzzle or known_symfony):
            continue
        for function in (n for n in _walk_nodes(tree.root_node) if n.type == 'function_definition'):
            name_node = function.child_by_field_name('name')
            params = function.child_by_field_name('parameters')
            body = function.child_by_field_name('body')
            if name_node is None or params is None or body is None:
                continue
            url_params, client_params = set(), set()
            for param in params.named_children:
                variable = next((c for c in param.named_children if c.type == 'variable_name'), None)
                type_node = next((c for c in param.named_children if c.type in {'named_type', 'primitive_type'}), None)
                if variable is None or type_node is None:
                    continue
                var = _text(variable, data).lstrip('$')
                type_name = _text(type_node, data).split('\\')[-1].casefold()
                if type_name in {'string', 'url'}:
                    url_params.add(var)
                if (known_guzzle and type_name == 'client') or (known_symfony and type_name == 'httpclientinterface'):
                    client_params.add(var)
            if not url_params or not client_params:
                continue
            found, pending = [], [body]
            while pending:
                node = pending.pop()
                if node is not body and node.type in {'function_definition', 'anonymous_function', 'arrow_function'}:
                    continue
                pending.extend(node.named_children)
                if node.type != 'member_call_expression':
                    continue
                receiver = node.child_by_field_name('object') or (node.named_children[0] if node.named_children else None)
                method_node = node.child_by_field_name('name') or next((c for c in node.named_children if c.type == 'name'), None)
                if receiver is None or method_node is None or _text(receiver, data).lstrip('$') not in client_params:
                    continue
                method = _text(method_node, data).lower()
                args = node.child_by_field_name('arguments') or next((c for c in node.named_children if c.type == 'arguments'), None)
                values = args.named_children if args else []
                values = [v.named_children[-1] if v.type == 'argument' and v.named_children else v for v in values]
                if method == 'request' and len(values) >= 2 and values[0].type in {'string', 'encapsed_string'}:
                    verb = _text(values[0], data).strip('\"\'').upper()
                    target = values[1]
                elif method in {'get', 'post', 'put', 'patch', 'delete', 'head', 'options'}:
                    verb, target = method.upper(), values[0] if values else None
                else:
                    continue
                if target is not None and target.type == 'variable_name' and _text(target, data).lstrip('$') in url_params:
                    found.append((verb, target.start_byte, node.start_byte))
            if len(found) != 1:
                continue
            fqn = f'{namespace}\\{_text(name_node, data)}'.strip('\\').casefold()
            if fqn in conflicts:
                continue
            if fqn in definitions:
                old_owner = owners.pop(fqn, None)
                if old_owner:
                    suppressed_offsets.get(old_owner, set()).discard(definitions[fqn][2])
                definitions.pop(fqn, None)
                conflicts.add(fqn)
                continue
            definitions[fqn] = (found[0][0], 0, found[0][2])
            owners[fqn] = rel
            suppressed_offsets.setdefault(rel, set()).add(found[0][2])

    calls_by_file, suppressed_sites, unresolved_by_file = {}, {}, {}
    for rel, (data, tree) in sources.items():
        text = data.decode('utf-8', 'replace')
        imports = {}
        for match in re.finditer(r'(?mi)^\s*use\s+function\s+([A-Za-z_\\][\w\\]*)\\([A-Za-z_]\w*)(?:\s+as\s+(\w+))?\s*;', text):
            fqn, name, alias = match.groups()
            key = f'{fqn}\\{name}'.strip('\\').casefold()
            if key in definitions:
                imports[(alias or name).casefold()] = definitions[key]
        if not imports:
            continue
        out, unresolved, suppressed = [], [], set()
        for node in _walk_nodes(tree.root_node):
            if node.type != 'function_call_expression':
                continue
            fn = node.child_by_field_name('function') or (node.named_children[0] if node.named_children else None)
            if fn is None or fn.type not in {'name', 'qualified_name'}:
                continue
            key = _text(fn, data).split('\\')[-1].casefold()
            record = imports.get(key)
            if record is None:
                continue
            args = node.child_by_field_name('arguments') or next((c for c in node.named_children if c.type == 'arguments'), None)
            values = args.named_children if args else []
            target = values[record[1]] if len(values) > record[1] else None
            if target is not None and target.type == 'argument' and target.named_children:
                target = target.named_children[-1]
            line, column = node.start_point.row + 1, node.start_point.column + 1
            suppressed.add((rel, line, column))
            raw, _ = _resolve_url(target, data, {}, constants=external_constants.get(rel, {}))
            location = _normalise_url(raw, True)
            if 'reason' in location:
                unresolved.append({'file': rel, 'line': line, 'column': column,
                                   'reason': 'dynamic or unsupported URL', 'client': f'{key} (local HTTP wrapper)'})
                continue
            out.append({'method': record[0], 'path': location['path'], 'client': f'{key} (local HTTP wrapper)',
                        'file': rel, 'line': line, 'column': column, 'symbol': None,
                        'evidence_type': 'static', 'source': 'tree-sitter', 'confidence': 'inferred',
                        'note': 'local PHP HTTP wrapper and call-site URL are statically matched'})
        if out: calls_by_file[rel] = out
        if unresolved: unresolved_by_file[rel] = unresolved
        if suppressed: suppressed_sites[rel] = suppressed
    return calls_by_file, suppressed_offsets, suppressed_sites, unresolved_by_file


def _swift_cross_file_wrappers(repo, source_files, external_constants):
    """Resolve SwiftPM-imported helpers that pass a URL to URLSession.data(from:)."""
    files = {path.relative_to(repo).as_posix(): path for path in source_files if path.suffix.lower() == '.swift'}
    modules = {}
    for rel in files:
        parts = Path(rel).parts
        if len(parts) > 2 and parts[0] == 'Sources':
            modules[rel] = parts[1]
    sources, definitions, owners, conflicts, suppressed_offsets = {}, {}, {}, set(), {}
    for rel, path in files.items():
        try:
            data = read_bytes_or_none(path)
        except OSError:
            data = None
        if data is None:
            continue
        tree = Parser(_LANGUAGES['.swift'][1]).parse(data)
        if tree.root_node.has_error:
            continue
        sources[rel] = (data, tree)
        module = modules.get(rel)
        if not module or b'URLSession' not in data:
            continue
        for function in (n for n in _walk_nodes(tree.root_node) if n.type == 'function_declaration'):
            children = function.named_children
            name_node = next((c for c in children if c.type == 'simple_identifier'), None)
            body = next((c for c in children if c.type == 'function_body'), None)
            params = [c for c in children if c.type == 'parameter']
            if name_node is None or body is None:
                continue
            url_params, session_params = [], set()
            for index, param in enumerate(params):
                identifiers = [c for c in param.named_children if c.type == 'simple_identifier']
                type_node = next((c for c in param.named_children if c.type == 'user_type'), None)
                if not identifiers or type_node is None:
                    continue
                type_name = _text(type_node, data).split('.')[-1]
                if type_name == 'URL' or type_name == 'String':
                    url_params.append((identifiers[-1], index, type_name))
                elif type_name == 'URLSession':
                    session_params.add(_text(identifiers[-1], data))
            if not url_params or not session_params:
                continue
            found, pending = [], [body]
            while pending:
                node = pending.pop()
                if node is not body and node.type in {'function_declaration', 'closure_expression'}:
                    continue
                pending.extend(node.named_children)
                if node.type != 'call_expression':
                    continue
                callee = node.named_children[0] if node.named_children else None
                if callee is None or callee.type != 'navigation_expression':
                    continue
                callee_text = _text(callee, data)
                method_match = re.fullmatch(r'([A-Za-z_]\w*)\.data', callee_text)
                if not method_match or method_match.group(1) not in session_params:
                    continue
                suffix = next((c for c in node.named_children if c.type == 'call_suffix'), None)
                args = next((c for c in suffix.named_children if c.type == 'value_arguments'), None) if suffix else None
                values = args.named_children if args else []
                for url_node, index, type_name in url_params:
                    name = _text(url_node, data)
                    if any(name in _text(arg, data) for arg in values) and (type_name == 'URL' or any('URL(string:' + name in _text(arg, data).replace(' ', '') for arg in values)):
                        found.append((index, node.start_byte))
            if len(found) != 1:
                continue
            fqn = f'{module}.{_text(name_node, data)}'
            if fqn in conflicts:
                continue
            if fqn in definitions:
                previous = owners.pop(fqn, None)
                if previous:
                    suppressed_offsets.get(previous, set()).discard(definitions[fqn][2])
                definitions.pop(fqn, None)
                conflicts.add(fqn)
                continue
            definitions[fqn] = ('GET', found[0][0], found[0][1])
            owners[fqn] = rel
            suppressed_offsets.setdefault(rel, set()).add(found[0][1])

    calls_by_file, suppressed_sites, unresolved_by_file = {}, {}, {}
    for rel, (data, tree) in sources.items():
        text = data.decode('utf-8', 'replace')
        imports = {}
        for match in re.finditer(r'(?m)^\s*import\s+([A-Za-z_]\w*)\s*$', text):
            module = match.group(1)
            for fqn, record in definitions.items():
                if fqn.startswith(module + '.'):
                    imports[fqn.split('.', 1)[1]] = (fqn, record)
        if not imports:
            continue
        out, unresolved, suppressed = [], [], set()
        for node in _walk_nodes(tree.root_node):
            if node.type != 'call_expression' or not node.named_children:
                continue
            callee = node.named_children[0]
            name = _text(callee, data)
            if name not in imports:
                continue
            fqn, (method, arg_index, _) = imports[name]
            suffix = next((c for c in node.named_children if c.type == 'call_suffix'), None)
            args = next((c for c in suffix.named_children if c.type == 'value_arguments'), None) if suffix else None
            values = args.named_children if args else []
            target = values[arg_index] if len(values) > arg_index else None
            if target is not None and target.type == 'value_argument' and target.named_children:
                target = target.named_children[-1]
            line, column = node.start_point.row + 1, node.start_point.column + 1
            suppressed.add((rel, line, column))
            raw, _ = _resolve_url(target, data, {}, constants=external_constants.get(rel, {}))
            location = _normalise_url(raw, True)
            if 'reason' in location:
                unresolved.append({'file': rel, 'line': line, 'column': column,
                                   'reason': 'dynamic or unsupported URL', 'client': f'{name} (local HTTP wrapper)'})
                continue
            out.append({'method': method, 'path': location['path'], 'client': f'{name} (local HTTP wrapper)',
                        'file': rel, 'line': line, 'column': column, 'symbol': None,
                        'evidence_type': 'static', 'source': 'tree-sitter', 'confidence': 'inferred',
                        'note': 'local Swift URLSession wrapper and call-site URL are statically matched'})
        if out: calls_by_file[rel] = out
        if unresolved: unresolved_by_file[rel] = unresolved
        if suppressed: suppressed_sites[rel] = suppressed
    return calls_by_file, suppressed_offsets, suppressed_sites, unresolved_by_file


def _csharp_cross_file_wrappers(repo, source_files, external_constants):
    """Resolve imported C# static helpers that forward URLs to typed HttpClient methods."""
    files = {path.relative_to(repo).as_posix(): path for path in source_files if path.suffix.lower() == '.cs'}
    sources, definitions, owners, conflicts, suppressed_offsets = {}, {}, {}, set(), {}
    for rel, path in files.items():
        try:
            data = read_bytes_or_none(path)
        except OSError:
            data = None
        if data is None:
            continue
        tree = Parser(_LANGUAGES['.cs'][1]).parse(data)
        if tree.root_node.has_error:
            continue
        text = data.decode('utf-8', 'replace')
        namespace_match = re.search(r'(?m)^\s*namespace\s+([A-Za-z_][\w.]*)\s*[;{]', text)
        namespace = namespace_match.group(1) if namespace_match else ''
        sources[rel] = (data, tree)
        for method_node in (n for n in _walk_nodes(tree.root_node) if n.type == 'method_declaration'):
            name_node = method_node.child_by_field_name('name')
            params = method_node.child_by_field_name('parameters')
            body = method_node.child_by_field_name('body')
            class_node = method_node.parent.parent if method_node.parent and method_node.parent.parent else None
            class_name_node = class_node.child_by_field_name('name') if class_node and class_node.type == 'class_declaration' else None
            if name_node is None or params is None or body is None or class_name_node is None:
                continue
            http_params, url_params = set(), {}
            for param_index, param in enumerate(params.named_children):
                name = param.child_by_field_name('name')
                typ = param.child_by_field_name('type')
                if name is None or typ is None:
                    continue
                parameter, type_name = _text(name, data), _text(typ, data).split('.')[-1]
                if type_name == 'HttpClient':
                    http_params.add(parameter)
                elif type_name in {'string', 'String', 'Uri'}:
                    url_params[parameter] = param_index
            if not http_params or not url_params:
                continue
            found, pending = [], [body]
            while pending:
                node = pending.pop()
                if node is not body and node.type in {'method_declaration', 'local_function_statement', 'lambda_expression'}:
                    continue
                pending.extend(node.named_children)
                if node.type != 'invocation_expression':
                    continue
                function = node.child_by_field_name('function')
                if function is None or function.type != 'member_access_expression':
                    continue
                receiver = function.child_by_field_name('expression')
                method = function.child_by_field_name('name')
                if receiver is None or method is None or _text(receiver, data) not in http_params:
                    continue
                verb_match = re.fullmatch(r'(Get|Post|Put|Patch|Delete|Head|Options)(?:Async|FromJsonAsync|AsJsonAsync|FromJsonAsAsyncEnumerable)', _text(method, data))
                if not verb_match:
                    verb_match = re.fullmatch(r'(Get|Post|Put|Patch|Delete|Head|Options)Async', _text(method, data))
                if not verb_match:
                    continue
                args = node.child_by_field_name('arguments')
                values = args.named_children if args else []
                values = [value.named_children[-1] if value.named_children else value for value in values]
                target_index = next((url_params[_text(value, data)] for value in values
                                     if value.type == 'identifier' and _text(value, data) in url_params), None)
                if target_index is not None:
                    found.append((verb_match.group(1).upper(), target_index, node.start_byte))
            if len(found) != 1:
                continue
            class_name = _text(class_name_node, data)
            fqn = f'{namespace}.{class_name}.{_text(name_node, data)}'.strip('.')
            if fqn in conflicts:
                continue
            if fqn in definitions:
                old_owner = owners.pop(fqn, None)
                if old_owner:
                    suppressed_offsets.get(old_owner, set()).discard(definitions[fqn][2])
                definitions.pop(fqn, None)
                conflicts.add(fqn)
                continue
            definitions[fqn] = (found[0][0], found[0][1], found[0][2])
            owners[fqn] = rel
            suppressed_offsets.setdefault(rel, set()).add(found[0][2])

    calls_by_file, suppressed_sites, unresolved_by_file = {}, {}, {}
    for rel, (data, tree) in sources.items():
        text = data.decode('utf-8', 'replace')
        imports = {}
        for match in re.finditer(r'(?m)^\s*using\s+(?:(static)\s+)?(?:(\w+)\s*=\s*)?([A-Za-z_][\w.]*)\s*;', text):
            is_static, alias, imported = match.groups()
            for fqn, record in definitions.items():
                if is_static and fqn.startswith(imported + '.'):
                    imports[fqn[len(imported) + 1:]] = (fqn, record)
                elif alias and fqn.startswith(imported + '.'):
                    imports[f'{alias}.{fqn.rsplit(".", 1)[-1]}'] = (fqn, record)
                elif not is_static and not alias:
                    namespace, _, rest = fqn.rpartition('.')
                    if namespace == imported:
                        parts = fqn.split('.')
                        if len(parts) >= 3:
                            imports['.'.join(parts[-2:])] = (fqn, record)
        if not imports:
            continue
        out, unresolved, suppressed = [], [], set()
        for node in _walk_nodes(tree.root_node):
            if node.type != 'invocation_expression':
                continue
            function = node.child_by_field_name('function')
            key = _text(function, data) if function is not None else ''
            record_entry = imports.get(key)
            if record_entry is None and function is not None and function.type == 'member_access_expression':
                record_entry = imports.get(_text(function.child_by_field_name('name'), data))
            if record_entry is None:
                continue
            fqn, (method, arg_index, _) = record_entry
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            target = values[arg_index] if len(values) > arg_index else None
            if target is not None and target.type == 'argument' and target.named_children:
                target = target.named_children[-1]
            line, column = node.start_point.row + 1, node.start_point.column + 1
            suppressed.add((rel, line, column))
            raw, _ = _resolve_url(target, data, {}, constants=external_constants.get(rel, {}))
            location = _normalise_url(raw, True)
            if 'reason' in location:
                unresolved.append({'file': rel, 'line': line, 'column': column,
                                   'reason': 'dynamic or unsupported URL', 'client': f'{key} (local HTTP wrapper)'})
                continue
            out.append({'method': method, 'path': location['path'], 'client': f'{key} (local HTTP wrapper)',
                        'file': rel, 'line': line, 'column': column, 'symbol': None,
                        'evidence_type': 'static', 'source': 'tree-sitter', 'confidence': 'inferred',
                        'note': 'local C# HTTP wrapper and call-site URL are statically matched'})
        if out: calls_by_file[rel] = out
        if unresolved: unresolved_by_file[rel] = unresolved
        if suppressed: suppressed_sites[rel] = suppressed
    return calls_by_file, suppressed_offsets, suppressed_sites, unresolved_by_file


def _cpp_cross_file_wrappers(repo, source_files, external_constants):
    """Resolve local C++ wrappers around cpp-httplib and CPR calls."""
    suffixes = {'.h', '.hpp', '.hh', '.hxx', '.cpp', '.cc', '.cxx'}
    files = {path.relative_to(repo).as_posix(): path for path in source_files if path.suffix.lower() in suffixes}
    sources, definitions, owners, conflicts, suppressed_offsets = {}, {}, {}, set(), {}
    for rel, path in files.items():
        try:
            data = read_bytes_or_none(path)
        except OSError:
            data = None
        if data is None:
            continue
        tree = Parser(_LANGUAGES[path.suffix.lower()][1]).parse(data)
        if tree.root_node.has_error:
            continue
        sources[rel] = (data, tree)
        namespace_ranges = []

        def collect_namespaces(node, scopes=()):
            if node.type == 'namespace_definition':
                name = node.child_by_field_name('name')
                body = node.child_by_field_name('body')
                if name is not None and body is not None:
                    nested = (*scopes, _text(name, data))
                    namespace_ranges.append((body.start_byte, body.end_byte, nested))
                    collect_namespaces(body, nested)
                return
            for child in node.named_children:
                collect_namespaces(child, scopes)

        try:
            collect_namespaces(tree.root_node)
        except RecursionError:
            record_unreadable(path, 'C++ namespace collection stopped at the nesting limit')
            continue
        for function in (n for n in _walk_nodes(tree.root_node) if n.type == 'function_definition'):
            declarator = function.child_by_field_name('declarator')
            body = function.child_by_field_name('body')
            function_declarator = next((n for n in _walk_nodes(declarator) if n.type == 'function_declarator'), None) if declarator else None
            parameters = function_declarator.child_by_field_name('parameters') if function_declarator else None
            name_node = function_declarator.child_by_field_name('declarator') if function_declarator else None
            if name_node is None or parameters is None or body is None:
                continue
            client_params, url_params = set(), set()
            for parameter in parameters.named_children:
                if parameter.type != 'parameter_declaration':
                    continue
                declarator_node = parameter.child_by_field_name('declarator')
                type_node = parameter.child_by_field_name('type')
                if declarator_node is None or type_node is None:
                    continue
                param_name = next((n for n in _walk_nodes(declarator_node) if n.type == 'identifier'), None)
                if param_name is None:
                    continue
                pname, ptype = _text(param_name, data), _text(type_node, data)
                if 'httplib::Client' in ptype:
                    client_params.add(pname)
                if 'string' in ptype or 'char' in ptype:
                    url_params.add(pname)
            if not url_params:
                continue
            found, pending = [], [body]
            while pending:
                node = pending.pop()
                if node is not body and node.type in {'function_definition', 'lambda_expression'}:
                    continue
                pending.extend(node.named_children)
                if node.type != 'call_expression':
                    continue
                callee = node.child_by_field_name('function')
                args = node.child_by_field_name('arguments')
                values = args.named_children if args else []
                function_name = _text(callee, data) if callee is not None else ''
                if callee is not None and callee.type == 'field_expression':
                    receiver = callee.child_by_field_name('argument') or callee.child_by_field_name('value')
                    verb_node = callee.child_by_field_name('field')
                    verb = _text(verb_node, data) if verb_node else ''
                    if receiver is not None and _text(receiver, data) in client_params and verb in {
                        'Get', 'Post', 'Put', 'Patch', 'Delete', 'Head', 'Options'} and values:
                        target = values[0]
                        if target.type == 'identifier' and _text(target, data) in url_params:
                            found.append((verb.upper(), next(
                                i for i, parameter in enumerate(parameters.named_children)
                                if any(n.type == 'identifier' and _text(n, data) == _text(target, data)
                                       for n in _walk_nodes(parameter))), node.start_byte))
                    continue
                if function_name.startswith('cpr::') and function_name.removeprefix('cpr::').capitalize() in {
                    'Get', 'Post', 'Put', 'Patch', 'Delete', 'Head', 'Options'} and values:
                    verb = function_name.rsplit('::', 1)[-1].upper()
                    nested = values[0]
                    nested_function = _text(nested.child_by_field_name('function'), data) if nested.type == 'call_expression' else ''
                    nested_args = nested.child_by_field_name('arguments') if nested.type == 'call_expression' else None
                    nested_values = nested_args.named_children if nested_args else []
                    if nested_function == 'cpr::Url' and nested_values and nested_values[0].type == 'identifier':
                        url_name = _text(nested_values[0], data)
                        if url_name in url_params:
                            found.append((verb, next(i for i, parameter in enumerate(parameters.named_children)
                                                     if any(n.type == 'identifier' and _text(n, data) == url_name
                                                            for n in _walk_nodes(parameter))), node.start_byte))
            if len(found) != 1:
                continue
            offset = function.start_byte
            scopes = [scope for start, end, scope in namespace_ranges if start <= offset < end]
            namespace = max(scopes, key=len) if scopes else ()
            fqn = '::'.join((*namespace, _text(name_node, data)))
            if fqn in conflicts:
                continue
            if fqn in definitions:
                old_owner = owners.pop(fqn, None)
                if old_owner:
                    suppressed_offsets.get(old_owner, set()).discard(definitions[fqn][2])
                definitions.pop(fqn, None)
                conflicts.add(fqn)
                continue
            definitions[fqn] = (found[0][0], found[0][1], found[0][2])
            owners[fqn] = rel
            suppressed_offsets.setdefault(rel, set()).add(found[0][2])

    calls_by_file, suppressed_sites, unresolved_by_file = {}, {}, {}
    for rel, (data, tree) in sources.items():
        text = data.decode('utf-8', 'replace')
        imported = {}
        for match in re.finditer(r'(?m)^\s*#\s*include\s*["<]([^">]+)[">]', text):
            reference = match.group(1)
            candidates = [(Path(rel).parent / reference).as_posix(), reference]
            target_file = next((candidate for candidate in candidates if candidate in files), None)
            if target_file is None:
                continue
            for fqn, record in definitions.items():
                if owners.get(fqn) == target_file:
                    imported[fqn] = record
                    if '::' not in fqn:
                        imported[fqn] = record
        for match in re.finditer(r'(?m)^\s*using\s+namespace\s+([\w:]+)\s*;', text):
            namespace = match.group(1)
            for fqn, record in definitions.items():
                if fqn.startswith(namespace + '::'):
                    imported[fqn[len(namespace) + 2:]] = record
        for match in re.finditer(r'(?m)^\s*using\s+([\w:]+)\s*;', text):
            qualified = match.group(1)
            if qualified in definitions:
                imported[qualified.rsplit('::', 1)[-1]] = definitions[qualified]
        if not imported:
            continue
        out, unresolved, suppressed = [], [], set()
        for node in _walk_nodes(tree.root_node):
            if node.type != 'call_expression':
                continue
            function = node.child_by_field_name('function')
            key = _text(function, data) if function is not None else ''
            record = imported.get(key)
            if record is None:
                continue
            args = node.child_by_field_name('arguments')
            values = args.named_children if args else []
            target = values[record[1]] if len(values) > record[1] else None
            line, column = node.start_point.row + 1, node.start_point.column + 1
            suppressed.add((rel, line, column))
            raw, _ = _resolve_url(target, data, {}, constants=external_constants.get(rel, {}))
            location = _normalise_url(raw, True)
            if 'reason' in location:
                unresolved.append({'file': rel, 'line': line, 'column': column,
                                   'reason': 'dynamic or unsupported URL', 'client': f'{key} (local HTTP wrapper)'})
                continue
            out.append({'method': record[0], 'path': location['path'], 'client': f'{key} (local HTTP wrapper)',
                        'file': rel, 'line': line, 'column': column, 'symbol': None,
                        'evidence_type': 'static', 'source': 'tree-sitter', 'confidence': 'inferred',
                        'note': 'local C++ HTTP wrapper and call-site URL are statically matched'})
        if out: calls_by_file[rel] = out
        if unresolved: unresolved_by_file[rel] = unresolved
        if suppressed: suppressed_sites[rel] = suppressed
    return calls_by_file, suppressed_offsets, suppressed_sites, unresolved_by_file


def _c_cross_file_wrappers(repo, source_files, external_constants):
    """Resolve included C helpers that configure a libcurl URL and method."""
    suffixes = {'.h', '.hh', '.hpp', '.hxx', '.c'}
    files = {path.relative_to(repo).as_posix(): path for path in source_files
             if path.suffix.lower() in suffixes}
    sources, definitions, owners, conflicts, suppressed_offsets = {}, {}, {}, set(), {}
    method_options = {
        'CURLOPT_HTTPGET': ('GET', r'1(?:[uUlL]*)'),
        'CURLOPT_POST': ('POST', r'1(?:[uUlL]*)'),
        'CURLOPT_UPLOAD': ('PUT', r'1(?:[uUlL]*)'),
        'CURLOPT_NOBODY': ('HEAD', r'1(?:[uUlL]*)'),
        'CURLOPT_CUSTOMREQUEST': (None, None),
        'CURLOPT_POSTFIELDS': ('POST', None),
        'CURLOPT_MIMEPOST': ('POST', None),
        'CURLOPT_HTTPPOST': ('POST', None),
    }
    for rel, path in files.items():
        try:
            data = read_bytes_or_none(path)
        except OSError:
            data = None
        if data is None:
            continue
        tree = Parser(_LANGUAGES[path.suffix.lower()][1]).parse(data)
        if tree.root_node.has_error:
            continue
        sources[rel] = (data, tree)
        for function in (n for n in _walk_nodes(tree.root_node) if n.type == 'function_definition'):
            declarator = function.child_by_field_name('declarator')
            body = function.child_by_field_name('body')
            function_declarator = next((n for n in _walk_nodes(declarator)
                                        if n.type == 'function_declarator'), None) if declarator else None
            parameters = function_declarator.child_by_field_name('parameters') if function_declarator else None
            name_node = function_declarator.child_by_field_name('declarator') if function_declarator else None
            if not name_node or name_node.type != 'identifier' or not parameters or not body:
                continue
            client_params, url_params = set(), set()
            for parameter in parameters.named_children:
                if parameter.type != 'parameter_declaration':
                    continue
                type_node = parameter.child_by_field_name('type')
                declarator_node = parameter.child_by_field_name('declarator')
                param_name = next((n for n in _walk_nodes(declarator_node) if n.type == 'identifier'), None) if declarator_node else None
                if type_node is None or param_name is None:
                    continue
                ptype, pname = _text(type_node, data), _text(param_name, data)
                if re.search(r'\bCURL\b', ptype):
                    client_params.add(pname)
                if re.search(r'\b(?:char|URL)\b', ptype):
                    url_params.add(pname)
            if not client_params or not url_params:
                continue
            urls, methods, unknown_method, pending = [], set(), False, [body]
            while pending:
                node = pending.pop()
                if node is not body and node.type in {'function_definition', 'lambda_expression'}:
                    continue
                pending.extend(node.named_children)
                if node.type != 'call_expression' or _text(node.child_by_field_name('function'), data) != 'curl_easy_setopt':
                    continue
                arguments = node.child_by_field_name('arguments')
                values = arguments.named_children if arguments else []
                if len(values) < 3 or values[0].type != 'identifier' or _text(values[0], data) not in client_params:
                    continue
                option, value = _text(values[1], data), values[2]
                if option == 'CURLOPT_URL' and value.type == 'identifier' and _text(value, data) in url_params:
                    index = next((i for i, parameter in enumerate(parameters.named_children)
                                  if any(n.type == 'identifier' and _text(n, data) == _text(value, data)
                                         for n in _walk_nodes(parameter))), None)
                    if index is not None:
                        urls.append((index, node.start_byte))
                elif option in method_options:
                    method, expected = method_options[option]
                    if expected is None and method is not None:
                        methods.add(method)
                    elif option == 'CURLOPT_CUSTOMREQUEST':
                        method = _literal(value, data)
                        method = method.upper() if method and method.upper() in _METHODS else None
                    elif not re.fullmatch(expected, _text(value, data)):
                        method = None
                    if method:
                        methods.add(method)
                    elif option != 'CURLOPT_CUSTOMREQUEST' and expected is not None:
                        unknown_method = True
            if len(urls) != 1 or len(methods) != 1 or unknown_method:
                continue
            fqn = _text(name_node, data)
            if fqn in conflicts:
                continue
            if fqn in definitions:
                previous = owners.pop(fqn, None)
                if previous:
                    suppressed_offsets.get(previous, set()).discard(definitions[fqn][2])
                definitions.pop(fqn, None)
                conflicts.add(fqn)
                continue
            definitions[fqn] = (next(iter(methods)), urls[0][0], urls[0][1])
            owners[fqn] = rel
            suppressed_offsets.setdefault(rel, set()).add(urls[0][1])

    calls_by_file, suppressed_sites, unresolved_by_file = {}, {}, {}
    for rel, (data, tree) in sources.items():
        imported = {}
        source_text = data.decode('utf-8', 'replace')
        for match in re.finditer(r'(?m)^\s*#\s*include\s*["<]([^">]+)[">]', source_text):
            reference = match.group(1)
            target = next((candidate for candidate in ((Path(rel).parent / reference).as_posix(), reference)
                           if candidate in files), None)
            if target:
                imported.update({name: record for name, record in definitions.items() if owners.get(name) == target})
        if not imported:
            continue
        calls, unresolved, suppressed = [], [], set()
        for node in _walk_nodes(tree.root_node):
            if node.type != 'call_expression':
                continue
            function = node.child_by_field_name('function')
            key = _text(function, data) if function else ''
            record = imported.get(key)
            if record is None:
                continue
            arguments = node.child_by_field_name('arguments')
            values = arguments.named_children if arguments else []
            target = values[record[1]] if len(values) > record[1] else None
            line, column = node.start_point.row + 1, node.start_point.column + 1
            suppressed.add((rel, line, column))
            raw, _ = _resolve_url(target, data, {}, constants=external_constants.get(rel, {}))
            location = _normalise_url(raw, True)
            if 'reason' in location:
                unresolved.append({'file': rel, 'line': line, 'column': column,
                                   'reason': 'dynamic or unsupported URL', 'client': f'{key} (local HTTP wrapper)'})
                continue
            calls.append({'method': record[0], 'path': location['path'], 'client': f'{key} (local HTTP wrapper)',
                          'file': rel, 'line': line, 'column': column, 'symbol': None,
                          'evidence_type': 'static', 'source': 'tree-sitter', 'confidence': 'inferred',
                          'note': 'local C libcurl wrapper and call-site URL are statically matched'})
        if calls:
            calls_by_file[rel] = calls
        if unresolved:
            unresolved_by_file[rel] = unresolved
        if suppressed:
            suppressed_sites[rel] = suppressed
    return calls_by_file, suppressed_offsets, suppressed_sites, unresolved_by_file


def map_http_clients(repo_path: Path, endpoints: dict, ignored_paths=None):
    calls, websocket_calls, skipped, exclusions, unresolved = [], [], [], {}, []
    source_files = list(_iter_source_files(repo_path, ignored_paths))
    cross_file_constants = _repo_url_constants_and_env(repo_path, source_files)
    route_names: dict[str, set[str]] = {}
    for endpoint in endpoints.get('endpoints', []):
        name, path = endpoint.get('route_name'), endpoint.get('path')
        if name and isinstance(path, str) and not endpoint.get('unresolved'):
            route_names.setdefault(name, set()).add(path)
    unique_route_names = {
        '__route_name__:' + name: next(iter(paths))
        for name, paths in route_names.items() if len(paths) == 1
    }
    if unique_route_names:
        cross_file_constants = {
            rel: {**values, **unique_route_names}
            for rel, values in cross_file_constants.items()
        }
        for path in source_files:
            cross_file_constants.setdefault(path.relative_to(repo_path).as_posix(), unique_route_names)
    cross_python_wrappers, cross_python_suppressed = _python_cross_file_wrappers(
        repo_path, source_files, cross_file_constants)
    cross_js_calls, cross_js_suppressed, cross_js_suppressed_sites, cross_js_unresolved = _js_cross_file_wrappers(
        repo_path, source_files, cross_file_constants)
    cross_go_calls, cross_go_suppressed, cross_go_suppressed_sites, cross_go_unresolved = _go_cross_file_wrappers(
        repo_path, source_files, cross_file_constants)
    cross_rust_calls, cross_rust_suppressed, cross_rust_suppressed_sites, cross_rust_unresolved = _rust_cross_file_wrappers(
        repo_path, source_files, cross_file_constants)
    cross_jvm_calls, cross_jvm_suppressed, cross_jvm_suppressed_sites, cross_jvm_unresolved = _jvm_cross_file_wrappers(
        repo_path, source_files, cross_file_constants)
    cross_ruby_calls, cross_ruby_suppressed, cross_ruby_suppressed_sites, cross_ruby_unresolved = _ruby_cross_file_wrappers(
        repo_path, source_files, cross_file_constants)
    cross_php_calls, cross_php_suppressed, cross_php_suppressed_sites, cross_php_unresolved = _php_cross_file_wrappers(
        repo_path, source_files, cross_file_constants)
    cross_swift_calls, cross_swift_suppressed, cross_swift_suppressed_sites, cross_swift_unresolved = _swift_cross_file_wrappers(
        repo_path, source_files, cross_file_constants)
    cross_csharp_calls, cross_csharp_suppressed, cross_csharp_suppressed_sites, cross_csharp_unresolved = _csharp_cross_file_wrappers(
        repo_path, source_files, cross_file_constants)
    cross_cpp_calls, cross_cpp_suppressed, cross_cpp_suppressed_sites, cross_cpp_unresolved = _cpp_cross_file_wrappers(
        repo_path, source_files, cross_file_constants)
    cross_c_calls, cross_c_suppressed, cross_c_suppressed_sites, cross_c_unresolved = _c_cross_file_wrappers(
        repo_path, source_files, cross_file_constants)
    for path in source_files:
        entry = _LANGUAGES.get(path.suffix)
        text_language = _TEXT_CLIENT_SUFFIXES.get(path.suffix.lower())
        if entry is None and path.suffix.lower() != '.html' and text_language is None:
            continue
        rel = path.relative_to(repo_path).as_posix()
        file_call_start, file_unresolved_start = len(calls), len(unresolved)
        try:
            source = read_bytes_or_none(path)
        except OSError:
            source = None
        if source is None:
            skipped.append({'path': rel, 'reason': 'unreadable'})
            continue
        calls.extend(cross_js_calls.get(rel, ()))
        unresolved.extend(cross_js_unresolved.get(rel, ()))
        calls.extend(cross_go_calls.get(rel, ()))
        unresolved.extend(cross_go_unresolved.get(rel, ()))
        calls.extend(cross_rust_calls.get(rel, ()))
        unresolved.extend(cross_rust_unresolved.get(rel, ()))
        calls.extend(cross_jvm_calls.get(rel, ()))
        unresolved.extend(cross_jvm_unresolved.get(rel, ()))
        calls.extend(cross_ruby_calls.get(rel, ()))
        unresolved.extend(cross_ruby_unresolved.get(rel, ()))
        calls.extend(cross_php_calls.get(rel, ()))
        unresolved.extend(cross_php_unresolved.get(rel, ()))
        calls.extend(cross_swift_calls.get(rel, ()))
        unresolved.extend(cross_swift_unresolved.get(rel, ()))
        calls.extend(cross_csharp_calls.get(rel, ()))
        unresolved.extend(cross_csharp_unresolved.get(rel, ()))
        calls.extend(cross_cpp_calls.get(rel, ()))
        unresolved.extend(cross_cpp_unresolved.get(rel, ()))
        calls.extend(cross_c_calls.get(rel, ()))
        unresolved.extend(cross_c_unresolved.get(rel, ()))
        if path.suffix.lower() != '.html' and (entry is not None or text_language is not None):
            websocket_calls.extend(_extract_websocket_calls(source, rel))
        if text_language is not None and entry is None:
            text_calls = _text_http_calls(source, rel, text_language, cross_file_constants.get(rel))
            if path.suffix.lower() == '.pl':
                text_calls.extend(_text_http_calls(source, rel, 'prolog', cross_file_constants.get(rel)))
            for item in text_calls:
                if 'reason' in item:
                    exclusions[item['reason']] = exclusions.get(item['reason'], 0) + 1
                    unresolved.append({key: item[key] for key in ('file', 'line', 'column', 'symbol', 'reason')})
                else:
                    calls.append(item)
            continue
        if entry is None:
            text = source.decode('utf-8', 'replace')
            parser = _FormParser(rel, text)
            try:
                parser.feed(text)
                parser.close()
                calls.extend(parser.calls)
                unresolved.extend(parser.unresolved)
            except (ValueError, RecursionError):
                skipped.append({'path': rel, 'reason': 'invalid HTML; partial results'})
            continue
        language, grammar = entry
        external_constants = cross_file_constants.get(rel, {})
        # These grammars cannot yield our supported patterns without the
        # corresponding marker. Avoid parsing unrelated large source trees.
        markers = {'c': b'curl_easy_setopt', 'cpp': (b'curl_easy_setopt', b'httplib', b'cpr::'), 'rust': (b'reqwest', b'ureq', b'surf::', b'isahc::', b'hyper::', b'hyper_util::', b'awc::'),
                   'php': (b'Http', b'GuzzleHttp', b'Psr\\Http\\Client'), 'csharp': (b'HttpClient', b'RestClient', b'RestRequest'), 'java': (b'HttpURLConnection', b'HttpRequest', b'RestTemplate', b'WebClient', b'RestClient', b'FeignClient', b'retrofit', b'HttpExchange', b'web.service.annotation', b'OkHttpClient', b'okhttp3', b'org.apache.http', b'org.apache.hc', b'ws.rs.client.', b'java.net.URL', b'openStream', b'kong.unirest', b'io.vertx.ext.web.client', b'RegisterRestClient', b'io.micronaut.http.client.annotation'),
                   'kotlin': (b'io.ktor.client', b'OkHttpClient', b'okhttp3', b'retrofit2.http', b'retrofit.http', b'HttpURLConnection', b'openStream'), 'swift': (b'URLSession', b'Alamofire'),
                   'ruby': (b'Net::HTTP', b'RestClient', b'HTTP.', b'HTTPX', b'Faraday', b'HTTParty'),
                   'csharp': (b'HttpClient', b'IHttpClientFactory', b'WebClient', b'RestClient', b'RestRequest', b'Flurl.Http', b'Refit', b'RestEase', b'HttpWebRequest', b'WebRequest.Create')}
        marker = markers.get(language)
        if marker and not any(part in source for part in (marker if isinstance(marker, tuple) else (marker,))):
            continue
        is_component = path.suffix.lower() in {'.vue', '.svelte'}
        tree = None if is_component else Parser(grammar).parse(source)
        if is_component:
            skipped.append({'path': rel, 'reason': 'component template expressions not analyzed'})
        elif tree.root_node.has_error:
            skipped.append({'path': rel, 'reason': 'parse errors; partial results'})
        bindings = None if is_component else _client_bindings(tree.root_node, source, external_constants) if language in {'javascript', 'typescript'} else _go_bindings(tree.root_node, source, external_constants) if language == 'go' else _python_clients(tree.root_node, source, external_constants) if language == 'python' else _csharp_clients(tree.root_node, source, external_constants) if language == 'csharp' else _java_http_clients(tree.root_node, source, external_constants) if language == 'java' else ({**_kotlin_okhttp_clients(tree.root_node, source, external_constants), 'kotlin_jdk_connections': _kotlin_jdk_url_connections(tree.root_node, source, external_constants)} if language == 'kotlin' else _kotlin_okhttp_clients(tree.root_node, source, external_constants)) if language == 'kotlin' else _rust_http_clients(tree.root_node, source) if language == 'rust' else _php_http_clients(tree.root_node, source, external_constants) if language == 'php' else ({'curl': _curl_configured_urls(tree.root_node, source, external_constants), 'httplib_clients': _cpp_httplib_clients(tree.root_node, source)} if language == 'cpp' else _curl_configured_urls(tree.root_node, source, external_constants)) if language in {'c', 'cpp'} else _swift_request_calls(tree.root_node, source) if language == 'swift' else _ruby_client_bindings(tree.root_node, source, external_constants) if language == 'ruby' else None
        wrappers = _js_wrappers(tree.root_node, source, external_constants) if tree is not None and language in {'javascript', 'typescript'} else _python_wrappers(tree.root_node, source, bindings) if tree is not None and language == 'python' else None
        if language == 'python' and wrappers:
            wrappers.update(cross_python_wrappers.get(rel, {}))
        suppressed_wrapper_sites = set()
        if language == 'python' and wrappers:
            for offset in wrappers.get('__suppressed_calls__', set()):
                line = source.count(b'\n', 0, offset) + 1
                line_start = source.rfind(b'\n', 0, offset) + 1
                suppressed_wrapper_sites.add((rel, line, offset - line_start + 1))
        if language in {'javascript', 'typescript'} and wrappers:
            for offset in wrappers.get('__suppressed_calls__', set()):
                line = source.count(b'\n', 0, offset) + 1
                line_start = source.rfind(b'\n', 0, offset) + 1
                suppressed_wrapper_sites.add((rel, line, offset - line_start + 1))
        if language == 'python':
            for offset in cross_python_suppressed.get(path, set()):
                line = source.count(b'\n', 0, offset) + 1
                line_start = source.rfind(b'\n', 0, offset) + 1
                suppressed_wrapper_sites.add((rel, line, offset - line_start + 1))
        if language in {'javascript', 'typescript'}:
            for offset in cross_js_suppressed.get(rel, set()):
                line = source.count(b'\n', 0, offset) + 1
                line_start = source.rfind(b'\n', 0, offset) + 1
                suppressed_wrapper_sites.add((rel, line, offset - line_start + 1))
        if language == 'go':
            for offset in cross_go_suppressed.get(rel, set()):
                line = source.count(b'\n', 0, offset) + 1
                line_start = source.rfind(b'\n', 0, offset) + 1
                suppressed_wrapper_sites.add((rel, line, offset - line_start + 1))
        if language == 'rust':
            for offset in cross_rust_suppressed.get(rel, set()):
                line = source.count(b'\n', 0, offset) + 1
                line_start = source.rfind(b'\n', 0, offset) + 1
                suppressed_wrapper_sites.add((rel, line, offset - line_start + 1))
        if language in {'java', 'kotlin'}:
            for offset in cross_jvm_suppressed.get(rel, set()):
                line = source.count(b'\n', 0, offset) + 1
                line_start = source.rfind(b'\n', 0, offset) + 1
                suppressed_wrapper_sites.add((rel, line, offset - line_start + 1))
        if language == 'ruby':
            for offset in cross_ruby_suppressed.get(rel, set()):
                line = source.count(b'\n', 0, offset) + 1
                line_start = source.rfind(b'\n', 0, offset) + 1
                suppressed_wrapper_sites.add((rel, line, offset - line_start + 1))
        if language == 'php':
            for offset in cross_php_suppressed.get(rel, set()):
                line = source.count(b'\n', 0, offset) + 1
                line_start = source.rfind(b'\n', 0, offset) + 1
                suppressed_wrapper_sites.add((rel, line, offset - line_start + 1))
        if language == 'swift':
            for offset in cross_swift_suppressed.get(rel, set()):
                line = source.count(b'\n', 0, offset) + 1
                line_start = source.rfind(b'\n', 0, offset) + 1
                suppressed_wrapper_sites.add((rel, line, offset - line_start + 1))
        if language == 'csharp':
            for offset in cross_csharp_suppressed.get(rel, set()):
                line = source.count(b'\n', 0, offset) + 1
                line_start = source.rfind(b'\n', 0, offset) + 1
                suppressed_wrapper_sites.add((rel, line, offset - line_start + 1))
        if language == 'cpp':
            for offset in cross_cpp_suppressed.get(rel, set()):
                line = source.count(b'\n', 0, offset) + 1
                line_start = source.rfind(b'\n', 0, offset) + 1
                suppressed_wrapper_sites.add((rel, line, offset - line_start + 1))
        if language == 'c':
            for offset in cross_c_suppressed.get(rel, set()):
                line = source.count(b'\n', 0, offset) + 1
                line_start = source.rfind(b'\n', 0, offset) + 1
                suppressed_wrapper_sites.add((rel, line, offset - line_start + 1))
        suppressed_wrapper_sites.update(cross_js_suppressed_sites.get(rel, set()))
        suppressed_wrapper_sites.update(cross_go_suppressed_sites.get(rel, set()))
        suppressed_wrapper_sites.update(cross_rust_suppressed_sites.get(rel, set()))
        suppressed_wrapper_sites.update(cross_jvm_suppressed_sites.get(rel, set()))
        suppressed_wrapper_sites.update(cross_ruby_suppressed_sites.get(rel, set()))
        suppressed_wrapper_sites.update(cross_php_suppressed_sites.get(rel, set()))
        suppressed_wrapper_sites.update(cross_swift_suppressed_sites.get(rel, set()))
        suppressed_wrapper_sites.update(cross_csharp_suppressed_sites.get(rel, set()))
        suppressed_wrapper_sites.update(cross_cpp_suppressed_sites.get(rel, set()))
        suppressed_wrapper_sites.update(cross_c_suppressed_sites.get(rel, set()))
        stack = [] if is_component else [tree.root_node]
        while stack:
            node = stack.pop()
            stack.extend(reversed(node.named_children))
            if node.type not in {'call', 'call_expression', 'invocation_expression', 'scoped_call_expression', 'member_call_expression', 'method_invocation'} and not (language == 'kotlin' and node.type in {'binary_expression', 'function_declaration', 'navigation_expression'}) and not (language in {'java', 'csharp'} and node.type == 'method_declaration'):
                continue
            if (language == 'kotlin' and node.type == 'navigation_expression' and node.parent is not None
                    and node.parent.type == 'call_expression' and node.parent.named_children
                    and node.parent.named_children[0].start_byte == node.start_byte):
                continue
            if language in {'javascript', 'typescript'} and node.start_byte in cross_js_suppressed.get(rel, set()):
                continue
            if language == 'go' and node.start_byte in cross_go_suppressed.get(rel, set()):
                continue
            if language == 'rust' and node.start_byte in cross_rust_suppressed.get(rel, set()):
                continue
            if language in {'java', 'kotlin'} and node.start_byte in cross_jvm_suppressed.get(rel, set()):
                continue
            if language == 'ruby' and node.start_byte in cross_ruby_suppressed.get(rel, set()):
                continue
            if language == 'php' and node.start_byte in cross_php_suppressed.get(rel, set()):
                continue
            if language == 'swift' and node.start_byte in cross_swift_suppressed.get(rel, set()):
                continue
            if language == 'csharp' and node.start_byte in cross_csharp_suppressed.get(rel, set()):
                continue
            if language == 'cpp' and node.start_byte in cross_cpp_suppressed.get(rel, set()):
                continue
            if language == 'c' and node.start_byte in cross_c_suppressed.get(rel, set()):
                continue
            if language == 'python' and (rel, node.start_point.row + 1, node.start_point.column + 1) in suppressed_wrapper_sites:
                continue
            if language == 'ruby' and (rel, node.start_point.row + 1, node.start_point.column + 1) in suppressed_wrapper_sites:
                continue
            if language == 'php' and (rel, node.start_point.row + 1, node.start_point.column + 1) in suppressed_wrapper_sites:
                continue
            if language == 'swift' and (rel, node.start_point.row + 1, node.start_point.column + 1) in suppressed_wrapper_sites:
                continue
            if language == 'csharp' and (rel, node.start_point.row + 1, node.start_point.column + 1) in suppressed_wrapper_sites:
                continue
            if language == 'cpp' and (rel, node.start_point.row + 1, node.start_point.column + 1) in suppressed_wrapper_sites:
                continue
            if language == 'c' and (rel, node.start_point.row + 1, node.start_point.column + 1) in suppressed_wrapper_sites:
                continue
            if language == 'python' and wrappers and node.start_byte in wrappers.get('__suppressed_calls__', set()):
                continue
            if language in {'javascript', 'typescript'} and wrappers and node.start_byte in wrappers.get('__suppressed_calls__', set()):
                continue
            if node.type == 'method_declaration' and language in {'java', 'csharp'}:
                extracted = _java_declarative_request(node, source, external_constants) if language == 'java' else _csharp_declarative_request(node, source)
            elif language == 'kotlin' and node.type == 'function_declaration':
                extracted = _kotlin_retrofit_declarative_request(node, source, external_constants)
            else:
                extracted = _extended_client(node, source, language, bindings, external_constants) if language in {'ruby','rust','php','csharp','java','kotlin','swift','c','cpp'} else _extract(node, source, language, bindings, wrappers, external_constants)
            if language == 'go' and node.type == 'call_expression' and extracted:
                variants = _go_table_request_candidates(node, tree.root_node, source)
                if variants:
                    extracted = variants
            if not extracted:
                continue
            for record in extracted if isinstance(extracted, list) else [extracted]:
                if 'reason' in record:
                    exclusions[record['reason']] = exclusions.get(record['reason'], 0) + 1
                    unresolved.append({'file': rel, 'line': node.start_point.row + 1, 'column': node.start_point.column + 1,
                                       'symbol': _symbol(node, source), 'reason': record['reason'],
                                       **({key: record[key] for key in ('method', 'client') if key in record}
                                          if language == 'python' else {})})
                    continue
                calls.append({**record, 'file': rel, 'line': node.start_point.row + 1, 'column': node.start_point.column + 1,
                              'symbol': _text(node.child_by_field_name('name'), source) if language == 'java' and node.type == 'method_declaration' else _symbol(node, source), 'evidence_type': 'static', 'source': 'tree-sitter',
                              'confidence': record.get('confidence', 'matched')})
        if is_component:
            from aletheore.http_pattern_engine import _script_blocks
            text = source.decode('utf-8', 'replace')
            markup = _FormParser(rel, text)
            try:
                markup.feed(text)
                markup.close()
                for call in markup.calls:
                    call.update({'confidence': 'inferred', 'note': 'component template context not fully verified'})
                calls.extend(markup.calls)
            except (ValueError, RecursionError):
                skipped.append({'path': rel, 'reason': 'component markup could not be analyzed'})
            offset = counted = 0
            for start, end in _script_blocks(text):
                offset += text.count('\n', counted, start)
                counted = start
                body = text[start:end].encode('utf-8')
                line_start = text.rfind('\n', 0, start) + 1
                column_offset = len(text[line_start:start].encode('utf-8'))
                script = Parser(Language(typescript.language_typescript())).parse(body)
                script_bindings = _client_bindings(script.root_node, body, external_constants)
                script_wrappers = _js_wrappers(script.root_node, body, external_constants)
                pending = [script.root_node]
                while pending:
                    child = pending.pop()
                    pending.extend(reversed(child.named_children))
                    if child.type not in {'call', 'call_expression'}:
                        continue
                    extracted = _extract(child, body, 'typescript', script_bindings, script_wrappers, external_constants)
                    if not extracted:
                        continue
                    line = child.start_point.row + 1 + offset
                    column = child.start_point.column + 1 + (column_offset if child.start_point.row == 0 else 0)
                    if 'reason' in extracted:
                        reason = extracted['reason']
                        exclusions[reason] = exclusions.get(reason, 0) + 1
                        unresolved.append({'file': rel, 'line': line, 'column': column, 'symbol': _symbol(child, body), 'reason': reason})
                        continue
                    calls.append({**extracted, 'file': rel, 'line': line, 'column': column, 'symbol': _symbol(child, body),
                                  'evidence_type': 'static', 'source': 'tree-sitter', 'confidence': 'inferred',
                                  'note': extracted.get('note') or 'component script context not fully verified'})
        # Additional structural patterns cover client aliases, constants and
        # component script blocks. Keep these as inferred: receiver identity,
        # framework routing and any normalized trailing slash can differ.
        if language in {'python', 'javascript', 'typescript'}:
            from aletheore.http_pattern_engine import _FileExtractor, _SOURCE, extract_file_call_sites
            try:
                text = source.decode('utf-8', 'replace')
                if path.suffix.lower() in {'.vue', '.svelte'}:
                    extra = extract_file_call_sites(rel, text)
                else:
                    token = _SOURCE.set(source)
                    try:
                        extra = _FileExtractor(rel, language, text).run(tree.root_node)
                    finally:
                        _SOURCE.reset(token)
                existing = {(c['file'], c['line'], c.get('column'), c['method'], c['path']) for c in calls[file_call_start:]}
                blocked_sites = {(u['file'], u['line'], u.get('column')) for u in unresolved[file_unresolved_start:]} | suppressed_wrapper_sites
                direct_sites = {(c['file'], c['line'], c.get('column'), c['method']) for c in calls[file_call_start:]}
                for item in extra.call_sites:
                    if item.kind != 'http' or item.method not in _METHODS or (rel, item.line, item.column) in blocked_sites:
                        continue
                    if (rel, item.line, item.column, item.method) in direct_sites:
                        continue
                    # Protocol-relative hosts may have been normalized as a
                    # path by the secondary parser. Never persist that host.
                    if re.match(r"^[rRuUfF]*[\"'`]+//", item.raw or ''):
                        continue
                    location = _normalise_url(item.target, True)
                    if 'reason' in location:
                        continue
                    key = (rel, item.line, item.column, item.method, location['path'])
                    if key in existing:
                        continue
                    existing.add(key)
                    calls.append({'method': item.method, 'path': location['path'], 'client': item.client,
                                  'file': rel, 'line': item.line, 'column': item.column, 'symbol': item.symbol,
                                  'evidence_type': 'static', 'source': 'tree-sitter', 'confidence': 'inferred',
                                  'note': 'additional client pattern; binding, origin and trailing slash are not verified'})
                existing_unresolved = {(u['file'], u['line'], u.get('column')) for u in unresolved[file_unresolved_start:]} | suppressed_wrapper_sites
                resolved_sites = {key[:3] for key in existing}
                for item in extra.unresolved:
                    if item.kind != 'http':
                        continue
                    reason = 'dynamic or unsupported URL'
                    key = (rel, item.line, item.column)
                    if key not in existing_unresolved and key not in resolved_sites:
                        existing_unresolved.add(key)
                        exclusions[reason] = exclusions.get(reason, 0) + 1
                        unresolved.append({'file': rel, 'line': item.line, 'column': item.column, 'symbol': item.symbol, 'reason': reason})
            except Exception:  # noqa: BLE001 - a supplemental extractor cannot abort the scan
                skipped.append({'path': rel, 'reason': 'additional client pattern analysis failed'})
    _attach_missing_call_symbols(repo_path, calls, source_files)
    for call in calls:
        call['is_test'] = _is_test_source(call.get('file', ''))
    for call in websocket_calls:
        call['is_test'] = _is_test_source(call.get('file', ''))
    calls.sort(key=lambda c: (c['file'], c['line'], c.get('column') or 0, c['method'], c['path']))
    links = match_http_calls(calls, endpoints)
    websocket_calls.sort(key=lambda c: (c['file'], c['line'], c.get('column') or 0, c['path']))
    websocket_links = match_websocket_calls(websocket_calls, endpoints)
    return {'checked': True, 'routes_checked': bool(endpoints.get('checked')), 'calls': calls, 'matches': links,
            'websocket_calls': websocket_calls, 'websocket_matches': websocket_links,
            'coverage': {'languages': ['javascript', 'typescript', 'python', 'go', 'ruby', 'rust', 'php', 'csharp', 'java', 'kotlin', 'swift', 'c', 'cpp', 'html', 'perl', 'crystal', 'nim', 'julia', 'r', 'haskell', 'ocaml', 'erlang', 'clojure', 'lua', 'zig', 'objective-c', 'pascal', 'ada', 'visual-basic', 'prolog'], 'skipped_files': skipped,
                         'excluded_calls': exclusions, 'unresolved_calls': unresolved,
                         'limitations': 'Static candidates do not establish service identity or execution. Simple single-assignment URL literals are resolved for text-adapter languages; lexical scope, dynamic configuration, wrappers, aliases, dynamic paths and methods may remain unresolved. Absolute origins are discarded; catch-all candidates may be error handlers or unrelated fallbacks.'}}


def match_http_calls(calls, endpoints):
    """Join calls to route evidence without assuming service identity."""
    routes = []
    for index, endpoint in enumerate(endpoints.get('endpoints') or []):
        if endpoint.get('unresolved'):
            continue
        if endpoint.get('protocol') not in (None, 'http'):
            continue
        shape = parse_template(endpoint.get('path'), preserve_middle_rest=True)
        if shape is not None:
            routes.append((index, endpoint, shape, _optional_segments(endpoint['path'], shape)))
    # Index by method and first literal segment. A full cross product is
    # prohibitive in large monorepos with thousands of calls and routes.
    route_index = defaultdict(list)
    routes_by_method = defaultdict(list)
    for idx, endpoint, shape, optional in routes:
        method = (endpoint.get('method') or '').upper()
        method = 'ANY' if method in {'', 'ANY', 'ALL', '*'} else method
        first = shape.segments[0] if shape.segments else ('lit', '')
        bucket = first[1] if first[0] == 'lit' else None
        if 0 in optional:
            bucket = None
        route_index[(method, bucket)].append((idx, endpoint, shape, optional))
        routes_by_method[method].append((idx, endpoint, shape, optional))
    links = []
    for call in calls:
        segments = path_segments(call['path'].split('?', 1)[0])
        first = segments[0].lower() if segments else ''
        methods = {call['method'], 'ANY'}
        if call['method'] == 'HEAD':
            methods.add('GET')
        buckets = {first, None}
        candidates = ([route for method in methods for route in routes_by_method.get(method, ())]
                      if '{param}' in first else
                      [route for method in methods for bucket in buckets for route in route_index.get((method, bucket), ())])
        route_path = call['path'].split('?', 1)[0]
        found = [(idx, ep, shape, optional) for idx, ep, shape, optional in candidates
                 if _compatible(route_path, shape, optional)]
        # Do not choose the most specific route: declaration order, mounts,
        # middleware and framework-specific dispatch can change which runs.
        for idx, endpoint, shape, optional in sorted(found, key=lambda item: item[0]):
            head_inferred = call['method'] == 'HEAD' and (endpoint.get('method') or '').upper() == 'GET'
            contract = endpoint.get('framework') == 'openapi'
            catchall = any(segment[0] == 'rest' for segment in shape.segments)
            wildcard_literal = any(value == '{param}' and segment[0] in {'lit', 'pat'}
                                   for value, segment in zip(segments, shape.segments))
            slash_uncertain = route_path != '/' and endpoint.get('path') != '/' and route_path.endswith('/') != (endpoint.get('path') or '').endswith('/')
            repeated_slash = '//' in route_path or '//' in (endpoint.get('path') or '')
            route_parts = path_segments(endpoint.get('path') or '')
            case_uncertain = any(segment[0] == 'lit' and value != '{param}' and value != original
                                 for value, segment, original in zip(segments, shape.segments, route_parts))
            integer_uncertain = any(segment[0] == 'param' and segment[1] == 'int' and re.fullmatch(r'-\d+', value)
                                    for value, segment in zip(segments, shape.segments))
            confidence = 'inferred' if optional or contract or head_inferred or catchall or wildcard_literal or slash_uncertain or repeated_slash or case_uncertain or integer_uncertain or endpoint.get('confidence') == 'inferred' else call['confidence']
            notes = [call.get('note')]
            if optional:
                notes.append('optional route parameter behavior varies by framework')
            if head_inferred:
                notes.append('HEAD may be served by a GET route; framework behavior varies')
            if catchall:
                notes.append('catch-all route may be an error handler or unrelated fallback')
            if wildcard_literal:
                notes.append('dynamic client path segment may or may not match the route')
            if slash_uncertain:
                notes.append('trailing slash behavior varies by framework')
            if repeated_slash:
                notes.append('repeated slash behavior varies by framework')
            if case_uncertain:
                notes.append('path case behavior varies by framework')
            if integer_uncertain:
                notes.append('negative integer parameter support varies by framework')
            note = '; '.join(item for item in notes if item) or None
            links.append({'call_file': call['file'], 'call_line': call['line'], 'call_column': call.get('column'), 'call_symbol': call['symbol'],
                          'client': call['client'], 'method': call['method'], 'literal_path': call['path'],
                          'endpoint_index': idx, 'endpoint_file': endpoint['file'], 'endpoint_line': endpoint['line'],
                          'endpoint_path': endpoint['path'], 'endpoint_method': endpoint['method'], 'endpoint_framework': endpoint.get('framework'), 'evidence_type': 'contract-candidate' if contract else 'static-match' if confidence == 'matched' else 'static-candidate', 'source': call['source'],
                          'confidence': confidence, 'endpoint_confidence': endpoint.get('confidence'),
                          'endpoint_note': endpoint.get('note'), 'call_note': note, 'ambiguous': len(found) > 1,
                          'call_is_test': call.get('is_test', False),
                          **({'call_repository': call['repository']} if call.get('repository') else {}),
                          **({'endpoint_repository': endpoint['repository']} if endpoint.get('repository') else {}),
                          **({'contract_reference_files': endpoint['contract_reference_files']} if endpoint.get('contract_reference_files') else {})})
    return links


def map_http_clients_multi_repo(repo_paths, ignored_paths=None):
    """Scan independent repositories together and link client calls to any route set.

    Repository labels are directory names (with numeric suffixes when names
    collide); absolute checkout paths are never written into evidence.
    """
    from aletheore.endpoints import map_api_endpoints

    roots = [Path(repo_paths)] if isinstance(repo_paths, (str, Path)) else [Path(path) for path in repo_paths]
    endpoints, calls, websocket_calls, repositories, coverage = [], [], [], [], []
    used_labels = set()
    for root in roots:
        base = root.name or 'repository'
        label, suffix = base, 2
        while label in used_labels:
            label, suffix = f'{base}-{suffix}', suffix + 1
        used_labels.add(label)
        endpoint_result = map_api_endpoints(root, ignored_paths=ignored_paths)
        # scan_repository keeps test-only routes out of route evidence; do the same so a call in one repository is not
        # matched to a fixture route in another.
        endpoint_result = {**endpoint_result, 'endpoints': [e for e in endpoint_result.get('endpoints', []) if not e.get('is_test')]}
        client_result = map_http_clients(root, endpoint_result, ignored_paths)
        repositories.append({'name': label, 'endpoints': len(endpoint_result.get('endpoints', [])),
                             'calls': len(client_result.get('calls', []))})
        coverage.append({
            'repository': label,
            'http': client_result.get('coverage'),
            'routes_truncated': endpoint_result.get('truncated', False),
            'unresolved_routes': sum(bool(endpoint.get('unresolved')) for endpoint in endpoint_result.get('endpoints', [])),
            'unresolved_route_includes': len(endpoint_result.get('unresolved_includes') or []),
        })
        endpoints.extend({**endpoint, 'repository': label} for endpoint in endpoint_result.get('endpoints', []))
        calls.extend({**call, 'repository': label} for call in client_result.get('calls', []))
        websocket_calls.extend({**call, 'repository': label} for call in client_result.get('websocket_calls', []))
    aggregate_endpoints = {'checked': True, 'endpoints': endpoints}
    calls.sort(key=lambda c: (c.get('repository', ''), c['file'], c['line'], c.get('column') or 0, c['method'], c['path']))
    websocket_calls.sort(key=lambda c: (c.get('repository', ''), c['file'], c['line'], c.get('column') or 0, c['path']))
    http_links = match_http_calls(calls, aggregate_endpoints)
    websocket_links = match_websocket_calls(websocket_calls, aggregate_endpoints)
    cross_http, local_http = [], []
    for link in http_links:
        target = cross_http if link.get('call_repository') != link.get('endpoint_repository') else local_http
        target.append(link)
    cross_websocket, local_websocket = [], []
    for link in websocket_links:
        target = cross_websocket if link.get('call_repository') != link.get('endpoint_repository') else local_websocket
        target.append(link)
    return {
        'checked': True, 'repositories': repositories, 'coverage': coverage, 'routes_checked': True,
        'calls': calls, 'matches': cross_http, 'local_matches': local_http,
        'websocket_calls': websocket_calls,
        'websocket_matches': cross_websocket, 'local_websocket_matches': local_websocket,
    }
