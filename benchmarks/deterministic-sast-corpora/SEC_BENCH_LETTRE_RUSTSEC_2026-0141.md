# lettre Boring TLS hostname verification (2026-12-28)

The Rust rule `rust-tls-hostname-boolean-inversion-hint` flags a direct
`accept_invalid_hostnames` or `*accept_invalid_hostnames` argument passed to
`verify_hostname` or `set_verify_hostname`. These Boring TLS APIs take an
enable-verification boolean, while lettre's option means accept invalid host
names. The two meanings must be inverted. The rule is LOW confidence and INFO
because identifier spelling plus method name cannot prove which concrete API
implementation is called.

The source case is RUSTSEC-2026-0141 (GHSA-4pj9-g833-qx53, CVE-2026-46428),
which affected lettre's Boring TLS backend through 0.11.21 and was fixed in
0.11.22. The upstream fix negates the option at both sync and async call sites.
The advisory says the native-tls and rustls backends are unaffected.

Fixture controls cover direct and borrowed unsafe arguments, the correct
negated form, and a differently named boolean. Semgrep 1.177.0 reported the
two direct unsafe cases and no safe controls, with no scan errors or skipped
rules. The local sec-bench-cache snapshot for lettre was empty, so this is a
source-backed regression fixture, not a replay against a checked-out real
project.

References:

- https://osv.dev/vulnerability/RUSTSEC-2026-0141
- https://github.com/lettre/lettre/commit/f5efffc88360dbdbfcef80f465e42d5bce68ca35
