# Cached Go TLS client-certificate replay: GHSA-8fh7-7q4q-cq52

## Scope

- Advisory: [GHSA-8fh7-7q4q-cq52](https://github.com/advisories/GHSA-8fh7-7q4q-cq52), Miren Runtime TLS client-certificate authentication bypass.
- Cached source snapshot: `/private/tmp/sec-bench-cache/mirendev__runtime__ghsa-8fh7-7q4q-cq52`, commit `a5f06de1c623adb1a13a49640e3c4f7c425e82dc`.
- The advisory identifies v0.11.0 as affected and v0.11.1 as fixed.

## Reproduced source path

In `pkg/rpc/state.go`, `setupServerTls` assigns `tls.RequestClientCert` at line 401 and installs a `VerifyConnection` callback that returns `nil` at line 412. `pkg/rpc/authenticator.go` then treats the first `r.TLS.PeerCertificates` entry as an authenticated identity without checking `VerifiedChains`. The callback is therefore not providing the certificate verification its comment suggests. The source snapshot contains the issue described by the advisory.

## Native scanner result

Aletheore's Go tree-sitter scanner found one LOW-confidence INFO candidate at `pkg/rpc/state.go:401` and reported zero skipped files. It requires a same-function TLS config receiver with a client CA pool, an unverified client-auth mode, and an explicitly no-op `VerifyConnection` callback. It resolves aliases for the `crypto/tls` import. This is a configuration candidate, not proof that an attacker can reach the authenticator or a runtime exploit reproduction.

The focused scanner suite checks the positive case, a strict `RequireAndVerifyClientCert` configuration, a selective verifier, missing client CAs, an incomplete config, replacing the config receiver after unsafe assignments, clearing a previously set CA pool, and keyed `tls.Config` literals. The tests passed (6). A cached-repository replay after adding receiver reset tracking still found exactly the same candidate, with zero skipped files.

## Limits

The check recognizes direct same-function assignments and keyed `tls.Config` literal fields. It does not resolve config aliases, interprocedural config construction, or certificate verification implemented through helpers. The finding remains LOW/INFO until broader held-out precision review.
