# Auth for the frameworks added in `extra_routes`, scored on real repositories

`labels.json` holds routes read by hand in real repositories, each with the auth the source gives it (`true`, `false`, or `null` when
the source does not say and the scanner must abstain). `score.py` scans the repositories and reports correct / wrong / missed / absent.

    git clone --depth 1 <url> ~/dev/endpoint-audit-repos/<repo>   # urls are in labels.json
    python benchmarks/endpoint-frameworks/score.py

The script exits 0 only when nothing is wrong, nothing is absent and no route is missed beyond `--max-missed` (default 0); 2 means a labelled
repository is not cloned, so a missing checkout can never pass as a clean run.

**What it is, and is not.** Thirty-two routes across twenty-one frameworks. Several labels come from bugs that this audit found on those same
repositories (a Qwik sign-in page read as a guard, Tapir `securityIn(stringBody)`, Padrino filters leaking across test blocks, Laminas
optional segments, Nickel mounted routers), so the set is a regression guard for those cases, not an unbiased precision estimate. The
unbiased measure for the older frameworks is `benchmarks/endpoint-realworld`.
