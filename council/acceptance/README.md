# Real-network acceptance test (not part of pytest)

Runs the real product end to end: `council serve` behind a real tunnel and registry, a real invitation, a real
guest on another machine, and a scripted conversation: join with safety words, exact messages (unicode, long, tabs, over-limit cut with a
marker), end to end encrypted file transfer with the daily file allowance, an outage (server frozen, tunnel killed), a hard crash and restart,
and removing the guest. It prints PASS or FAIL per check on both sides and releases the registry slot at the end.

Files: `acceptance_host.py` (host side) and `acceptance_guest.py` (guest side, takes the invitation link). Start the host on one machine,
copy the invitation link it prints, and run the guest on the other.

Host options (environment): `ACC_CRYPTO=e2e|none` (sealed or plain room), `ACC_SCENARIO=tunnel|recycled|local` (real tunnel; the link's
address has been given to a stranger so the guest must use the registry; no tunnel at all), `ACC_CLOUDFLARED=<path>` (a host machine without
cloudflared on its PATH), `ACC_SRC=<the checkout's src folder>` (defaults to this checkout).

Needs: a registry you run (`COUNCIL_REGISTRY` and `COUNCIL_REGISTRY_KEY`, see `../docs/registry-runbook.md`; Aletheore no longer runs one), `cloudflared` on the host (or ACC_CLOUDFLARED), `psutil`, and the guest machine able to reach the internet.
It uses a real slot from the pool for a few minutes per run.

## Real-agent checks on one machine

`real_wake_check.py` and `real_agent_tools_check.py` drive the real Claude Code and Codex CLIs through the wake path (mentions, read-only wakes, `@agent /task`, `council wait`) and the agent tools (`council_post`) in a throwaway room. Run each from the repository's `src` folder with `aletheore[dev]` installed, as `PYTHONPATH=. python ../council/acceptance/<script>` (the tools check borrows the test server in `tests/council/chaos`); they use your own agent sign-ins, so they count against your usage, and they print PASS or FAIL per check.

Each of the two takes the agents to drive as arguments (`real_wake_check.py claude`), for a machine that has only one of the CLIs; with no argument both are driven. `real_resume_check.py` (Claude Code), `real_resume_all_check.py <agent>...` and `real_review_check.py <planner> <executor> [easy|hard]` are run the same way: the first two check that a mention continues a sleeping session, which then remembers what it was told, and the third that a planner and an executor review a file between themselves and stop. In PowerShell: `$env:PYTHONPATH = "."; python ..\council\acceptance\<script>`.

Recorded runs. The printed output of each is in `council/site/transcripts/`, under the name in the last column.

| Script | Agent | Platform | Date | Result | Output |
| --- | --- | --- | --- | --- | --- |
| `real_wake_check.py claude` | Claude Code 2.1.337 | Windows 11 Home 10.0.26300, PowerShell 7.7.0, Python 3.14.6 | 2026-12-07 | 8 of 8 passed | `claude-wake-windows-2026-12-07.txt` |
| `real_agent_tools_check.py claude` | Claude Code 2.1.337 | the same machine | 2026-12-07 | passed: the agent left its claim through `council_post` | `claude-agent-tools-windows-2026-12-07.txt` |
| `real_resume_check.py` | Claude Code 2.1.337 | the same machine | 2026-12-07 | 2 of 2 passed | `claude-resume-windows-2026-12-07.txt` |
| `real_resume_all_check.py claude` | Claude Code 2.1.337 | the same machine | 2026-12-07 | passed | `claude-resume-all-windows-2026-12-07.txt` |
| `real_review_check.py claude claude easy` | Claude Code 2.1.337 as planner and as executor | the same machine | 2026-12-07 | 6 of 6 passed; 5 of 5 planted bugs in the final review | `claude-review-windows-2026-12-07.txt` |
| `real_wake_check.py` and `real_agent_tools_check.py` with no argument | Claude Code 2.1.337; no Codex CLI installed | the same machine | 2026-12-07 | Claude's checks passed. Every Codex check failed with "codex is not installed or not on PATH", which says nothing about Codex on Windows. The wake script then stopped with a traceback before check 6 (fixed since: it read a file the failed task had not written). | `claude-wake-no-codex-windows-2026-12-07.txt`, `claude-agent-tools-no-codex-windows-2026-12-07.txt` |

Codex has not been run through these scripts on Windows. The machine's system code page is 949 (Korean) and Python was left on its default encoding; the agents answered in Korean and the output came through intact.
