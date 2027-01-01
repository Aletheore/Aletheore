# Cached AnyIO IDNA/TLS hostname replay: GHSA-82r6-8w77-94w6

## Scope

- Advisory: [GHSA-82r6-8w77-94w6](https://github.com/advisories/GHSA-82r6-8w77-94w6), TLS certificate spoofing caused by differing IDNA processing for DNS and TLS hostname verification.
- Affected versions: AnyIO before 4.14.2; fixed in 4.14.2.
- Cached snapshot: `/private/tmp/sec-bench-cache/agronholm__anyio__ghsa-82r6-8w77-94w6`, commit `eb562e6462ee46b1904e50b02ce00a858cdeb200`.

## Source path and native result

In the cached snapshot, `_core/_sockets.py:getaddrinfo` encodes internationalized hostnames with `idna.encode(host, uts46=True)` at line 653 before passing the encoded value to the backend resolver. `connect_tcp` calls that resolver with `target_host`, then passes the original `remote_host` as the TLS wrapper hostname at line 262. `streams/tls.py:TLSStream.wrap` passes that raw string to `SSLContext.wrap_bio(server_hostname=...)`, where Python SSL applies its IDNA 2003 conversion. The different mappings create the certificate-hostname mismatch described in the advisory.

Aletheore's native Python AST check found one LOW/INFO CWE-297 candidate at `src/anyio/_core/_sockets.py:262`, linked to the IDNA 2008 resolver call at line 653. It reported zero skipped source files. The check follows a direct local resolver function and a TLS wrapper whose `server_hostname` parameter reaches `wrap_bio` without an IDNA 2008 conversion. It does not prove the input is non-ASCII or attacker-controlled, nor that a connection is redirected; it remains a candidate.

## Controls and performance

Focused tests cover the unsafe paired flow, same-host unrelated sink controls, and the fixed TLS wrapper pattern that applies `idna2008_resolve` before `wrap_bio`. The focused native TLS and Go TLS/XML/orchestrator suites passed (87 tests). Ruff, Python compilation, and `git diff --check` passed.

The check also scanned Aletheore's full repository in 0.85 seconds with zero findings and zero skipped files after adding lexical prefiltering. The parser only opens ASTs for Python files containing relevant IDNA or TLS markers.

## Limits

The current native proof is same-module for the IDNA-aware resolver and calling function, then links to a recognized TLS wrapper. Dynamic dispatch, re-exported resolver functions, cross-module resolver aliases, custom SSL implementations, and IDNA behavior hidden behind wrappers remain outside the model. It is a LOW-confidence candidate and not a replacement for dependency advisory matching or TLS runtime tests.
