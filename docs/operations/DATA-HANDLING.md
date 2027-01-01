# Data Handling

**Purpose:** State what data Aletheore handles now that it runs no hosted service.
**Status:** Active baseline
**Owner:** Arihant Kaul
**Related Documents:** [README.md](README.md), [../../SECURITY.md](../../SECURITY.md)
**Last Updated:** 2026-12-28

## Today

Aletheore is software you run yourself. Scans, evidence, the search index, the dashboard, custom skills and Council rooms stay
on your machine. There is no Aletheore server that receives them.

The CLI still contacts other services for some work: OSV and package registries for dependency checks, PyPI for update checks,
Sentry for crash reports (`aletheore config crash-reporting off` turns that off), and an AI or embedding provider when you
choose one. The [privacy policy](https://www.aletheore.com/privacy) lists them.

## Data from the former hosted service

Aletheore used to run a GitHub App with a dashboard, paid plans, managed audits, hosted embeddings and synced custom skills, and
a registry for Council's free tunnels. To ask what is still held about you, or to have it deleted, write to
[support@aletheore.com](mailto:support@aletheore.com).

The rules that applied while the service ran are in this file's git history.
