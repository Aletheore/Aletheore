# Security

**Purpose:** Define how security issues should be reported and handled.
**Status:** Active baseline
**Owner:** ArihantK15
**Related Documents:** [Security tab](https://github.com/Aletheore/Aletheore/security), [docs/operations/DATA-HANDLING.md](docs/operations/DATA-HANDLING.md)
**Last Updated:** 2026-12-28

## Purpose

This document defines the current security reporting and handling process for Aletheore. Aletheore is software you run yourself; the hosted service it once had has ended.

## Supported Scope

Security reports may cover:

- The local Aletheore CLI and scanner.
- The GitHub Action.
- The MCP server, the local dashboard and Council.
- The VS Code extension and the websites.
- Repository evidence handling and local credential storage.
- CI and release security configuration.

## Reporting

Do not report suspected vulnerabilities through public issues.

Preferred: [open a private security advisory](https://github.com/Aletheore/Aletheore/security/advisories/new) for this repository (enabled). If that's unavailable, email [support@aletheore.com](mailto:support@aletheore.com). Include enough detail to reproduce the issue without exposing third-party secrets.

Include:

- Affected component.
- Steps to reproduce.
- Expected impact.
- Whether the issue affects local users, Council guests, or CI.

Do not include live secrets, private repository contents, or credentials in the report.

## Response Targets

| Severity | Examples | First Response Target |
| --- | --- | ---: |
| Critical | Remote code execution from scanning a repository, secret leakage, a Council authentication bypass, a compromised release. | 24 hours |
| High | Reading or writing files outside the scanned repository, SSRF to private infrastructure, reading a sealed Council room without being admitted. | 48 hours |
| Medium | Denial of service, weakened isolation, unsafe defaults, a check that can be skipped. | 5 business days |
| Low | Hardening gaps, misleading docs, non-exploitable configuration weakness. | Best effort |

These are response targets, not contractual SLAs.

## Data From the Former Hosted Service

See [docs/operations/DATA-HANDLING.md](docs/operations/DATA-HANDLING.md). A report that data from that service is exposed is treated as critical.

## Disclosure

Please give maintainers a reasonable opportunity to investigate and patch before public disclosure. Coordinated disclosure timing will depend on impact, exploitability, and whether active abuse is suspected.

## Current Limitations

- This project is not yet SOC 2 certified.
- A formal enterprise security packet is not yet complete.
- Public vulnerability disclosure process details may evolve over time.
