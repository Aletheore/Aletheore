# LMDeploy PyZMQ pickle receive replay (2026-12-28)

## Scope

Replayed the custom Python unsafe-deserialization rule against the cached
affected-version snapshot for [GHSA-2vh9-42vm-xmv2](https://github.com/advisories/ghsa-2vh9-42vm-xmv2)
(CVE-2025-66455). The advisory identifies `EngineP2PConnection.handle_zmq_recv`
and `recv_pyobj()` in `lmdeploy/pytorch/disagg/conn/engine_conn.py` as the
pickle-deserialization path. It notes that pickle payload execution happens
during object reconstruction, before a later type check could protect it.

## Replay

- Snapshot: `/private/tmp/sec-bench-cache/InternLM__lmdeploy__ghsa-2vh9-42vm-xmv2`
- Snapshot commit: `eb94bd8cb4155eb055e2404d8304a7af089a6099`
- Target: `lmdeploy/pytorch/disagg/conn/engine_conn.py:79`
- Rule: `python-unsafe-deserialization`
- Semgrep: 1.177.0, OSS engine, strict mode, 10-second per-rule timeout
- Before the change: 0 findings, 0 errors, 0 skipped rules
- After the change: 1 finding at line 79, 0 errors, 0 skipped rules
- Marked fixture replay: both `recv_pyobj()` forms found; `recv_json()` and
  `recv()` controls stayed quiet

## Whole-repository replay

The exact rule was also run over the entire cached repository in strict mode.
Semgrep considered 1,568 tracked files, scanned 743 Python targets, and
excluded 166 files through `.semgrepignore`. The updated rule reported six
findings with zero errors and zero skipped rules; the baseline rule reported
five. The only added hit is the advisory's `recv_pyobj()` sink at
`engine_conn.py:79`. The other five are existing direct `pickle.loads()`
candidates and remain unconfirmed in this advisory replay. These totals are
candidate counts, not a repository-wide precision score.

The rule now includes the PyZMQ `recv_pyobj()` method as an unsafe
deserialization API. This is a MEDIUM-confidence, WARNING-level dangerous-API
finding. It does not claim every matching socket is externally reachable or
that this static scan reproduces remote code execution; the advisory and
surrounding setup establish those conditions for this snapshot.
