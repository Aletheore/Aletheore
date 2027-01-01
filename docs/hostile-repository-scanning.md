# Hostile-repository scanning

A scanned repository is attacker-controlled input. This page lists what the deterministic scanner does about that,
how each defense is tested, and what it cannot cover. Nothing here uses an LLM, runs repository code, or needs the
network.

## What is covered

Rows marked † ship in the trust-boundary pull request (#1956), which builds on #1942; until it merges they describe the intended behaviour.

| Threat | Defense | Where |
| --- | --- | --- |
| `.aletheore.json` hides findings (`ignored_paths`, `disabled_checks`, `accepted_secrets`) † | Measured and surfaced as `config_warnings`; a PR that adds one shows a "Scan configuration changed" section | `config_suppression.py`, `history.py`, `pr_comment.py`, `evidence.py` |
| Giant file to dodge the secrets scan † | No size cap; files over 10 MB are streamed in windows with overlap, same result as a whole-file scan | `secrets.py` |
| Source file that makes a compiler read or print files outside the repo (`include_str!`, `#include "/etc/..."`) † | Such sources are never handed to the compiler and are reported as `source-reads-outside-repository` | `language_tools.py` |
| Finding text that breaks out of the PR comment (links, mentions, HTML, images) † | Every repository-controlled string is neutralized; tested against a GitHub-flavoured-Markdown renderer | `pr_comment.py` |
| Code that runs when the repo is built, installed or opened | Pure-Python hook detectors for all 13 languages plus repo level (npm scripts, `setup.py`, `build.rs`, Gradle, MSBuild, Composer, Gemfile, Package.swift, Makefile, devcontainer, git hooks...); payload signatures decide the tier | `build_hook_scanner.py` |
| Hooks hidden in committed dependency trees | `node_modules/*/package.json` lifecycle scripts and virtualenv `.pth`, `sitecustomize.py`, `usercustomize.py` are read directly | `build_hook_scanner.py` |
| Committed binaries and archives | Magic-byte detection (renamed files are found), parsed in a resource-limited subprocess: ELF/PE/Mach-O imports and entropy, .NET member refs, JVM class constant pools, Python `.pyc`, wasm, dex, phar metadata, zip/tar/ar/7z/RAR members with path-traversal, symlink, bomb, encryption and depth limits; secrets and payload signatures inside members | `binary_artifact_scanner.py`, `binary_probe.py` |
| Payloads hidden from `strings` (XOR/ADD decode loops, stack-built strings) | Optional: when Zword is installed the binary is decompiled, the decode loop (single-byte XOR/ADD/SUB, or repeating-key XOR by known-plaintext attack) or stack string is recovered; RC4 and AES (ECB or CBC, any IV) payloads whose key is stored in the same binary, as a string or as raw bytes beside the ciphertext, are recovered without Zword by trying those bytes as keys from the original file bytes, and payload signatures run on the recovered text | `zword_bridge.py` |
| Trojan Source, invisible characters, homoglyph identifiers, NUL bytes, whitespace padding | Checked in every source and build file, including `vendor/`, `dist/` and `build/`, ignoring the repo's own `ignored_paths` | `source_integrity_scanner.py` |
| Parser bombs (deep nesting, huge lines, invalid UTF-8) in any of the 13 languages † | A file that exhausts an extractor is reported as skipped with a reason; it never crashes the scan | `scanner/graph.py`, `http_client_calls.py`, `test_hostile_language_matrix.py` |
| Symlinks to files outside the repo † | Never followed | `test_hostile_trust_boundary.py` |

## Tiers

Hook and binary findings follow one rule. A hook or binary on its own is INFO (it exists, review it). One strong
payload signature, or two signatures, is MEDIUM. Two signatures including a strong one is HIGH. Strong signatures:
download-and-run, decode-and-run, reverse-shell, persistence. Source-integrity findings are HIGH for bidirectional
controls and tag characters in code, MEDIUM otherwise. Production precision is the job of PR review, not this scanner.

## Optional dependencies

`pip install 'aletheore[binary]'` adds `lief`, `dnfile` and `xdis`. Without them the binary lane still runs on
strings, signatures, archives, JVM, wasm, dex and phar; import tables, section entropy, .NET and `.pyc` analysis are
reduced. The finding then says its imports were not read, and the scan lists the scanner under skipped checks. Zword is found through `ALETHEORE_ZWORD` or `PATH`; without it, hidden-string
recovery is skipped and the executable is still reported.

Skipped checks also give the number of paths that could not be read while looking for binaries, and the first of them.

## Measured

- Hook scanner: 0 false MEDIUM/HIGH on 46 real repositories.
- Binary lane: on 25 large open-source repositories the only MEDIUM findings were Django's deliberate
  path-traversal tar fixtures (correct) and, before the fix, Gradle wrapper jars and `libcrypto.a` (now INFO).
- Source integrity: 0 HIGH on 25 repositories (about 35k files); the remaining MEDIUMs are tests that exercise
  unicode on purpose.
- Zword: recovers the hidden `curl ... | sh` command from XOR, ADD and stack-string implants that `strings` cannot
  see, in under a second per binary.
- Real malware, 397 packages: 199 PyPI and 198 npm samples drawn at random (fixed seed) from Datadog's public
  `malicious-software-packages-dataset`, read as data and never executed. Counting only content-based findings at
  MEDIUM or above (the encrypted-archive flag every sample carries does not count): PyPI 70% (140 of 199), npm 59%
  (118 of 198). Extracted source alone gives PyPI 65% and npm 53%. Running the benchmark found real defects that were
  fixed: two quadratic regexes that let a multi-megabyte line stall the scan for two minutes, `exec` of decrypted, `chr`-joined or
  downloaded values in `setup.py` that was rated INFO, install scripts that were never read, and payloads kept in
  ordinary modules that run on import. The misses that remain are mostly packages that do nothing deterministic
  tools can call malicious (a lone `requests.get`, a hostname lookup, a dependency-confusion version number).
- False positives on 81 local repositories after these changes: the only new MEDIUM is a file that really builds
  and runs `exec(base64.b64decode(...))` on a remote host.

## Known limits

- Wrapper jars (Gradle, Maven) are verified by hash against `wrapper_hashes.py`. Regenerate it with
  `python scripts/refresh_wrapper_hashes.py` when new wrapper versions ship; a wrapper-shaped jar with an unknown hash is MEDIUM.
- Encrypted zip, 7z and RAR archives are retried with the passwords malware archives conventionally use
  (`infected`, `malware`, `password`, ...) and inspected when one works. When none does, the archive is reported MEDIUM
  as encrypted and uninspectable, since a committed archive nobody can read is itself a hiding place. RAR is extracted with 7-Zip (`7zz`, `7z`), then `unar`, then `bsdtar`, whichever first yields files; `unar` is
  the one that reads compressed, solid and header-encrypted RAR (`brew install unar`), because Homebrew's 7-Zip lacks the
  RAR codecs. Extractors run with a file-size and CPU limit, and symlink members are never kept or followed. With none
  installed, only headers, names, symlinks and sizes are checked and the archive says so. The weak-password retry is
  tested end to end on zip, 7z and RAR (real RAR5 and header-encrypted RAR5 samples open with `password`).
- Hidden-payload recovery covers single-byte XOR/ADD/SUB loops, repeating-key XOR (period up to 16, plaintext holding a
  known command fragment), stack strings, and RC4 or AES whose key is stored in the binary. A key derived at run time,
  fetched from a server, or held only in memory, and payloads downloaded at run time, cannot be recovered without
  running the program, which the scanner never does; such a binary is still reported as an executable with its
  capabilities and (for committed unreadable data) its entropy flags.
- A source file nested deeper than the analyzers can follow is skipped from the AST stages (and says so); the secrets,
  hook and source-integrity scanners still read it.
- Semgrep is off in hosted scans, so none of the above depends on it.
