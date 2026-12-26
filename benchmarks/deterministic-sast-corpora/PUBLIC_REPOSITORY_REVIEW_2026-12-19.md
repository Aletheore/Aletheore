# Public repository rule-hit review — development sample (2026-12-19)

## Method and limits

This is a deterministic, manually triaged 50-hit sample from 52 observed findings. The selection key is SHA-256 over `aletheore-public-review-v1|<cohort>|<path>|<rule-id>|<line>`, sorted ascending; the first 50 rows are included. The two unselected rows are reported below. The scanner branch was `6c5e4772`; Semgrep reported version `1.177.0`.

These snapshots were already used during rule refinement, so this is **not held-out precision evidence** and cannot promote a rule. The Django REST Framework scans also emitted timeout warnings for other rules/files; the population is observed findings, not a complete recall census. The React/Redux RealWorld snapshot has no npm lockfile. All custom findings remain detailed-view hints under the 50-hit/80% promotion gate.

Pinned public source snapshots:

- `perwendel/spark` at `030e9d00125cbd1ad759668f85488aba1019c668`
- `encode/django-rest-framework` at `4bb9a3c48427867ef1e46f7dee945a4c25a4f9b8`
- `gothinkster/react-redux-realworld-example-app` at `ee72eba4056392c95a27bc48d385d3f54ba38a18`

## Triage summary

- 14 confirmed dependency-policy findings: each is a floating npm semver range in a snapshot with no lockfile.
- 3 contextual JavaScript matches from the DRF docs API: two expected JSON parse fallbacks and one integer-field radix hint; none establishes a vulnerability.
- 1 contextual raw-HTML match in RealWorld is mitigated by explicit sanitization.
- 1 potential portability issue: an unencoded read of the package version file.
- 31 findings remain unconfirmed from local source context; they stay hints and are not counted as true positives.

This conservative lower bound is 14/50 (28%) for confirmed findings. The set mixes dependency policy, correctness/performance hints, and security hints, so this is not a security precision estimate. It is below the backlog target if interpreted as a single precision score; consequently no rules are promoted. The unconfirmed cases require deeper reachability, deployment, and concurrency review before classification.

## Selected findings

| # | Snapshot | Path:line | Rule | Manual disposition |
|---:|---|---|---|---|
| 1 | realworld | `src/components/Article/index.js:60` | `raw-html-output` | Contextual false positive: `marked(article.body, {sanitize: true})` sanitizes this markup before the sink. |
| 2 | realworld | `package.json:13` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 3 | drf-python | `setup.py:20` | `python-repository-file-read-without-visible-size-cap` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 4 | drf-python | `setup.py:13` | `python-repository-file-read-without-visible-size-cap` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 5 | realworld | `package.json:18` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 6 | drf-python | `setup.py:20` | `python-text-read-no-encoding` | Potential portability issue: text decoding uses the platform default while reading the package version. |
| 7 | drf-python | `rest_framework/fields.py:138` | `python-unbounded-recursion` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 8 | drf-python | `rest_framework/templatetags/rest_framework.py:264` | `python-unbounded-recursion` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 9 | drf-python | `setup.py:31` | `python-setup-install-command` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 10 | drf-python | `rest_framework/renderers.py:372` | `python-check-then-act-map-update` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 11 | realworld | `package.json:16` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 12 | realworld | `package.json:23` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 13 | realworld | `package.json:11` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 14 | drf-python | `rest_framework/schemas/generators.py:96` | `python-check-then-act-map-update` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 15 | drf-python | `rest_framework/filters.py:210` | `python-mutable-default` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 16 | drf-python | `rest_framework/utils/representation.py:76` | `python-unbounded-recursion` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 17 | drf-python | `rest_framework/metadata.py:117` | `python-unbounded-recursion` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 18 | drf-python | `rest_framework/filters.py:183` | `python-mutable-default` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 19 | drf-python | `setup.py:32` | `python-setup-install-command` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 20 | drf-python | `rest_framework/serializers.py:1197` | `python-unbounded-recursion` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 21 | realworld | `package.json:12` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 22 | drf-python | `rest_framework/utils/serializer_helpers.py:107` | `python-none-and-literal-identity` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 23 | drf-python | `rest_framework/renderers.py:345` | `python-check-then-act-map-update` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 24 | realworld | `package.json:15` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 25 | drf-python | `rest_framework/schemas/generators.py:162` | `python-unbounded-recursion` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 26 | drf-javascript | `rest_framework/static/rest_framework/docs/js/api.js:135` | `javascript-swallowed-exception` | Contextual false positive: empty catch intentionally ignores malformed JSON from a user-edited field. |
| 27 | drf-python | `rest_framework/parsers.py:86` | `python-repository-file-read-without-visible-size-cap` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 28 | realworld | `package.json:10` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 29 | realworld | `package.json:21` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 30 | spark | `src/main/java/spark/Response.java:251` | `java-cookie-flags-unset-hint` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 31 | spark | `src/main/java/spark/resource/AbstractResource.java:133` | `java-swallowed-exception` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 32 | drf-python | `rest_framework/schemas/generators.py:111` | `python-unbounded-recursion` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 33 | spark | `src/main/java/spark/Request.java:408` | `java-unsynchronized-lazy-init` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 34 | spark | `src/main/java/spark/Service.java:64` | `bind-all-interfaces` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 35 | realworld | `package.json:6` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 36 | drf-javascript | `rest_framework/static/rest_framework/docs/js/api.js:117` | `javascript-parseint-missing-radix` | Low-signal style hint: this branch accepts values tagged as integer; no harmful behavior established. |
| 37 | drf-python | `rest_framework/utils/encoders.py:62` | `python-swallowed-exception` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 38 | drf-javascript | `rest_framework/static/rest_framework/docs/js/api.js:141` | `javascript-swallowed-exception` | Contextual false positive: empty catch intentionally ignores malformed JSON from a user-edited field. |
| 39 | drf-python | `rest_framework/exceptions.py:56` | `python-unbounded-recursion` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 40 | drf-python | `rest_framework/exceptions.py:48` | `python-unbounded-recursion` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 41 | realworld | `package.json:17` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 42 | drf-python | `rest_framework/schemas/inspectors.py:27` | `python-unbounded-recursion` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 43 | drf-python | `rest_framework/utils/breadcrumbs.py:14` | `python-unbounded-recursion` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 44 | spark | `src/main/java/spark/QueryParamsMap.java:116` | `java-check-then-act-map-update` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 45 | drf-python | `rest_framework/fields.py:131` | `python-check-then-act-map-update` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 46 | spark | `src/main/java/spark/utils/ClassUtils.java:164` | `java-unbounded-recursion` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |
| 47 | realworld | `package.json:20` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 48 | realworld | `package.json:22` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 49 | realworld | `package.json:14` | `npm-floating-dependency-version` | Confirmed configuration finding: semver range; no npm lockfile in this snapshot. |
| 50 | drf-python | `setup.py:28` | `python-setup-install-command` | Unconfirmed hint: local match inspected; additional dataflow, lifecycle, or concurrency context is required to establish impact. |

## Deterministic exclusions

These two observed findings fell outside the 50-row selection:

- drf-python: `rest_framework/urlpatterns.py:37` — `python-unbounded-recursion`.
- realworld: `package.json:19` — `npm-floating-dependency-version`.

## Next validation

Collect a fresh, untouched repository cohort before claiming precision. Preserve revisions, scanner version, rule catalog digest, scan errors, and every reviewed hit. Evaluate rule IDs separately; only add `precision_validation` metadata for a rule after it independently reaches at least 50 reviewed hits and 80% confirmed precision. Until then, the scanner correctly keeps it as a hint.
