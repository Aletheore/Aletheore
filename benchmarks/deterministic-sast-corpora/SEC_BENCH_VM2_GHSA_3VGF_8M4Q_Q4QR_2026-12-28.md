# vm2 typed-array prototype advisory replay (2026-12-28)

The sec-bench cache contains the affected `vm2` source snapshot at commit
`c8c232530b860cfecf6f94bc8d0d0890aa381460`; its package version is `3.11.7`.
The advisory affects versions from `3.11.0` through versions before `3.11.8`.
It describes sandbox code mutating host TypedArray and ArrayBuffer prototypes.
See the [GitHub Advisory](https://github.com/advisories/GHSA-3vgf-8m4q-q4qr)
and [OSV record](https://osv.dev/vulnerability/CVE-2026-92953).

The local Semgrep prototype-pollution rule was replayed directly against the
cached `lib/setup-sandbox.js` and `lib/setup-node-sandbox.js` files. It returned
zero findings, errors, or skipped rules. This is an SCA version vulnerability;
the rule does not model the sandbox escape or claim that these internal source
files contain an application-level `__proto__` merge.

Aletheore's native npm reachability pass was exercised with a small consumer
harness using the package's documented `VM` constructor and `run()` API from a
mapped Express route. The advisory remained attached, and the result was
`package_call_reachable` at `server.js:5`. The scanner does not infer that
`VM.run` is the advisory's affected symbol because the advisory supplies no
structured affected-export metadata. This is route/package reachability
evidence, not exploit reproduction or proof that the route accepts arbitrary
attacker-controlled code.

The focused SCA integration regression passed. The cached project is a package
source snapshot, not a real downstream consumer; the consumer harness is a
deterministic integration test and is not held-out precision evidence.
