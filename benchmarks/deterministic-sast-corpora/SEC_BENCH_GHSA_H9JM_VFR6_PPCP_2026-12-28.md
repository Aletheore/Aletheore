# Cached real-project replay: GHSA-h9jm-vfr6-ppcp

Date: 2026-12-28

## Scope and provenance

Replayed the cached affected-version Go source snapshot for the public LDAP injection advisory GHSA-h9jm-vfr6-ppcp (CWE-90). The cache was at commit `7416c53ba6c9cac5fc60b5f1047cc38b03d7dbe0`. This was an offline static replay; no target was run and no exploit was attempted.

## Aletheore native graph result

- Mapped 162 API endpoints and analyzed 13,111 Go call edges.
- Reported zero graph skips.
- Reached the shared LDAP search sink at `auth/iam_ldap.go:175` from three request paths:
  - Authorization header: `s3api/middlewares/authentication.go:76`
  - Presigned credential query: `s3api/middlewares/presign-auth.go:69`
  - Multipart form credential from the Fiber request body stream: `s3api/middlewares/object-post-auth.go:74`
- The multipart path follows request body stream -> multipart parser constructor and `Parse()` -> returned `Fields` map -> credential parser -> account lookup -> LDAP filter. The request body fallback through `ctx.BodyRaw()` is also covered.
- The replay also produced separate LDAP operation candidates in the admin controller. They are additional review candidates and are not attributed to this advisory.

The reported items remain LOW-confidence internal graph candidates. The replay supports static reachability to the unescaped LDAP filter; it does not establish exploitability or replace a runtime reproduction.

## Regression coverage and validation

Added positive and safe-control cases for Fiber `BodyStream()` and `BodyRaw()` through a receiver-backed multipart parser, a returned `Fields` map, and credential parsing. Unsafe LDAP filter interpolation is reported; `ldap.EscapeFilter` stays quiet. The safe controls also verify source attribution points to the request body rather than multipart boundary or size metadata.

Validation:
- Go graph taint selection: 105 passed.
- Ruff on the changed Go graph and fixture files: passed.
- Real cached graph replay: 162 endpoints, 13,111 edges, 6 total candidates, zero skips; the advisory sink has the three request paths above.

This is development-cohort evidence for the Go graph implementation, not held-out precision evidence.
