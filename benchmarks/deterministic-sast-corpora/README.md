# External corpora for deterministic SAST evaluation

This directory documents candidate external datasets for evaluating Aletheore's
deterministic static-analysis rules. It does not vendor datasets, run a scanner
against external targets, or add network access to normal tests. Keep fetched
corpora outside the repository and pin each upstream revision and dataset
release when recording results.

## Sources and intended use

| Source | Best use here | Scope and limits | Handling |
| --- | --- | --- | --- |
| [OWASP Benchmark](https://owasp.org/projects/benchmark) | Labeled Java/Python vulnerability and clean-case scoring for common web CWEs | Runnable SAST/DAST/IAST benchmark with deliberately planted, scored cases. The OWASP project page lists GPL-2.0; do not copy its cases into this repository. | Evaluate a separately checked-out, pinned copy; preserve its scoring and report its version. |
| [PrimeVul](https://github.com/DLVulDet/PrimeVul) | Held-out vulnerable/patched function evaluation and C/C++ language coverage | Current README describes roughly 7k vulnerable and 229k benign functions from real C/C++ projects. Repository code is MIT-licensed; verify the dataset and source-project terms separately. Labels and functions are research data, not proof every scanner finding is exploitable. | Select a reproducible subset and keep project/revision metadata with every result. Avoid tuning and scoring on the same samples. |
| [CWE-Bench-Java](https://github.com/iris-sast/cwe-bench-java) | Real-project Java patch pairs for path traversal, command injection, XSS, and code injection | 120 CVEs with buggy/fixed source and fix metadata. The benchmark repository is MIT-licensed, while fetched project snapshots retain their upstream licenses. | Prefer the published metadata and patch pairs; record the license of each project snapshot. |
| [SecJS-Benchmark](https://github.com/SecJS-Vuln-Benchmark/SecJS-Benchmark) | JavaScript CVE and patch evaluation | The framework is Apache-2.0, but the repository does not include the packaged dataset; its construction workflow fetches full projects whose licenses remain upstream-specific. | Treat as an optional corpus acquisition workflow, not an immediately available fixture set. Record acquired snapshot provenance and licenses. |
| [CASTLE-Benchmark](https://github.com/CASTLE-Benchmark/CASTLE-Benchmark) | Small, controlled C SAST checks across common CWEs | 250 hand-crafted C programs covering 25 CWEs, with labeled JSON and source files. The repository lists MIT; its micro-benchmark results should complement real-project results, not stand in for them. | Use as an opt-in regression/scorecard input; retain the upstream version and expected labels. |
| [Semgrep community rules](https://github.com/semgrep/semgrep-rules) | Discover language APIs, edge cases, and candidate rule ideas | Useful as a rule catalog, not a ground-truth vulnerability corpus. It uses the separate Semgrep Rules License. | Study behavior and write independently tested rules; check license terms before copying or adapting rule text. |
| [OSV and GitHub Advisory Database](https://github.com/github/advisory-database) | Dependency vulnerability/SCA evaluation | Package/version advisories do not provide source-code SAST labels for the deterministic rules in this task. | Defer to an SCA-specific benchmark and keep it separate from SAST precision/recall. |
| Disclosed bug-bounty reports and writeups | Find vulnerability patterns, framework idioms, and candidate test scenarios | Reports vary in verification, completeness, context, and licensing; they are not consistently labeled source-code corpora. | Use for research and manually validate any derived regression case; preserve attribution and applicable terms. |
| Nuclei templates | Understand DAST checks and payload patterns | Network/request checks are not source-code SAST rules. | Keep out of deterministic SAST tests. Review template licensing before reuse. |
| Live bounty scope aggregators | Identify currently authorized DAST assets | Scope is time-sensitive and program-specific; a listed target is not blanket authorization for arbitrary scanning. | Not a SAST corpus. Never use these lists to start active scans in this project. |

## Additional scanner and research integrations

These user-supplied repositories broaden the roadmap beyond SAST datasets.
Treat each as a separate source of rules or integration ideas; do not copy
payloads or templates into production without checking licensing, provenance,
and safe behavior.

| Source | Workstream | Intended use | Integration boundary |
| --- | --- | --- | --- |
| [projectdiscovery/nuclei](https://github.com/projectdiscovery/nuclei) | DAST | Compare its template model and supported protocols with the bounded web/API engine; use selected templates as inspiration for opt-in, authorized checks. | No unrestricted network scans. Preserve per-target budgets, request caps, timeouts, and visible omissions. Check template licensing before reuse. |
| [PayloadsAllTheThings](https://github.com/swisskyrepo/PayloadsAllTheThings) | Payload research | Discover parser, encoding, and bypass edge cases for SAST fixtures and local DAST regression tests. | Keep production checks safe and non-destructive; validate each case and retain attribution/license metadata. |
| [HackTricks](https://github.com/HackTricks-wiki/hacktricks) | Security research | Find attack paths and hardening details that suggest deterministic checks. | Treat as research, not ground truth; verify claims against primary documentation and add safe controls. |
| [reconftw](https://github.com/six2dez/reconftw) | Authorized recon | Inform future in-scope asset discovery and program-scope ingestion. | Do not run against targets without explicit authorization; discovery never grants scan permission. |
| [awesome-security-hardening](https://github.com/decalage2/awesome-security-hardening) | Configuration hardening | Map relevant CIS-style checks and hardening tools to deterministic configuration rules. | Pin the actual standard/tool versions and add positive and safe configuration fixtures. |
| [Prowler](https://github.com/prowler-cloud/prowler) | IaC hardening; future cloud posture | Its [local IaC provider](https://prowler.com/open-source) can review Terraform, Kubernetes, and other infrastructure configuration; the [official action guide](https://github.com/prowler-cloud/prowler/blob/master/docs/user-guide/tutorials/prowler-app-github-action.mdx) documents SARIF output. The broader AWS/Azure/GCP/Kubernetes account checks remain a separate integration. | Local IaC review is available through the existing opt-in `--check-infrastructure` flag and does not invoke cloud providers or their credential chain. Any future account scan must require explicit provider selection and report permissions, provider coverage, and skipped checks. |
| [Infisical](https://github.com/Infisical/infisical) | Secret management | Added a narrow detector for Infisical service-token syntax, with synthetic positive, malformed-token, boundary, and redaction controls. | Detection is local and format-based; it does not authenticate to Infisical or retrieve managed secret values. |

Hardening research has also produced a deterministic Kubernetes rule for an
explicit `allowPrivilegeEscalation: true` setting, with a paired
`allowPrivilegeEscalation: false` safe control. The optional infrastructure
check now also invokes Prowler's local IaC provider when installed and
normalizes its SARIF findings. This does not use cloud credentials or replace
Prowler's live account posture checks; those remain a separate integration.

## Evaluation procedure

1. Fetch corpora only into an explicitly configured external directory. Record upstream URL, commit/release, checksums, license metadata, scanner/rule revision, and dataset subset in the result artifact.
2. Run vulnerable and fixed snapshots with the same scanner configuration. Preserve benchmark-specific exclusions and ground-truth rules; do not infer that every alert on a vulnerable project is a true positive.
3. Normalize findings by project, file, line range, and CWE/rule family. Report recall and precision only for samples with reviewable ground truth, along with false positives on clean cases and the number of unscorable cases.
4. Keep a held-out set for final reporting. Use small, manually reviewed, license-compatible examples for committed regression fixtures; keep larger or restricted corpora external.
5. Run this evaluation as an explicit opt-in job. Unit tests must not download repositories, execute benchmark projects, or contact live targets.

The repository already has an internal reviewed bug corpus at
`benchmarks/pr-review-benchmark/cases/`. Its injected and real-project cases
are useful supplemental evidence, but they are a different benchmark with its
own scoring method and must not be mixed into external SAST scorecards without
separate labeling.
