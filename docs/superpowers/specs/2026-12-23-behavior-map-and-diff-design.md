# Behavior map and behavior diff: design

Date: 2026-12-23. Status: draft, waiting for approval. Builds on function facts (PR 1955).

## Intent

On every pull request, Aletheore should say what the program now does differently, read from the code with no model:

```text
POST /refunds
  - no longer requires user.is_admin        app.py:7
  + can now answer 409 "too big"            app.py:8
  + now writes table audit_log              service.py:13
  ~ call to pay.example: timeout 30 -> 300  service.py:9
```

A diff shows changed lines and a review gives opinions. This shows changed consequences, and has something true to say even
when nothing is broken. To do that for everything a program does, the scan first has to record everything a program does.
So the order is: close the mapping gaps in all 13 languages, then build the diff.

## Goals

1. One **behavior map**: every starting point of a program, and every effect reachable from it.
2. The same coverage in Python, JavaScript, TypeScript, Java, Kotlin, C#, Go, Rust, PHP, Ruby, Swift, C and C++.
3. Coverage that is measured. "Covered" means a test plants the pattern and the scan finds it.
4. A behavior diff over the map, for routes, jobs, commands, consumers and exported functions.

## Non-goals

- New languages.
- Running the target program, or using a model to decide what changed.
- Judging whether a change is good. The diff states facts; review stays separate.

## What would make this a failure

- One false "check removed" after a refactor. When the scan cannot tell, it says so.
- Long comments nobody reads. A formatting-only pull request must produce nothing.
- Silent holes. Anything skipped, cut or unresolved is reported as such.

## Evidence so far

A throwaway comparison on top of function facts was run on a small example and on 145 commits of four public apps.

- It found a removed admin check, a new table write, a changed timeout and a lost job retry, and ignored a check that had only
  moved into a helper.
- 98 of the 145 commits produced no output. One commit titled "docs: update test coverage information in README" had also added
  author-only checks to three routes, and the comparison showed them.
- Noise came from formatting, reworded conditions, and calls wrongly linked into test files.

The gaps below come from two probes: a unique marker planted in each code construct in each language, and a scan of a sample
repository of configuration files. "Read" means found by reading the code. "Check" means suspected and to be settled by the
stage 0 tests before any fix is written.

## Gap register

Every row is in scope. Stage 0 adds any further gap it finds to this table, and a stage is finished only when its rows are closed
or moved to "Known limits" with a reason.

### A. What is lost inside code

Each row has a fixture that passes in every language it names: `src/tests/behavior/constructs.py` holds one for each construct in each
language, and its list of known gaps is empty. That shows each construct is recorded where the fixture has it. How often it is missed or
misread in real repositories has not been measured; part 2 begins with that. A first review found rows that passed their fixture and were
still open (A12: only settings had a hash, and formatting changed it; A22: assertion macros and code inside macros were left out), plus
five gaps with no row. They are fixed and tested in `test_function_facts_forms.py`, `_passed_in`, `_statements`, `_names` and `_spots`. Rows A18 to A20 and A25 are covered by `test_function_facts_embedded.py` and `test_function_facts_completeness.py`.

| # | Gap | Where | Source |
| --- | --- | --- | --- |
| A1 | Top-level statements (`cron.schedule(...)`, app setup, static initialisers) | All except C, where it does not apply; Ruby class bodies are kept | Probe |
| A2 | Settings assigned to another object (`client.timeout = 30`) and local values | All | Matrix |
| A3 | Options in object or struct literals (`{verify: false}`, `http.Client{Timeout: ...}`) when not passed directly as an argument | All, as a named setting | Matrix |
| A4 | Conditions that do not exit (`if`, ternary, `while`) unless a call happens to sit inside them | All | Probe |
| A5 | Deletes written as a statement (`del x[k]`, `delete x.k`, `unset`) | Python, JS, TS, PHP | Probe |
| A6 | Keyed reads (`config["x"]`). Environment reads are already mapped separately | All | Matrix |
| A7 | Class-level annotations and attributes (`[Authorize]`, `@Controller`) | JS, TS, C#, PHP, Swift, C++ | Matrix |
| A8 | A file's lone constant | Python, JS, TS, Go, Kotlin, Rust, Swift, PHP, C, C++ | Matrix; a file needs two constants today |
| A9 | Implicit return values | Ruby; expression bodies in JS, TS, Kotlin, C#, Ruby and Swift | Matrix |
| A10 | Returned errors are not recorded as errors | Go, Rust, C | Probe |
| A11 | An empty `catch` or `except` records nothing, which is the case that matters most | All with exceptions | Read |
| A12 | Call arguments are cut at 120 characters and other text at 160, without a flag, so a change past the cut is invisible | All | Read |
| A13 | A call keeps only its nearest branch, not the whole chain of conditions | All | Read |
| A14 | In `if err := g(); err != nil`, `g()` is labelled as running in the `else` | Go | Probe |
| A15 | No record that a call runs in a loop, a transaction, a lock, a `defer`/`finally`, or a `try` | All | Probe |
| A16 | No record of whether an async call is awaited, detached or spawned | All that have it (not PHP) | Matrix: the call is found, its mode is not recorded |
| A17 | Per-function limits (160 calls, 120 guards, 40 returns, 40 raises). They are counted when hit, but a diff must not read a cut as a removal | All | Read |
| A18 | `.vue` and `.svelte` scripts have no function facts | JS, TS | Read |
| A19 | Code in templates (`.erb`, `.cshtml`, `.razor`, `.jsp`, `.blade.php`) and notebooks | Ruby, C#, Java, PHP, Python | Check |
| A20 | Files over 1 MB, minified files and files that fail to parse are skipped without a fact saying so | All | Read |
| A21 | Code in property accessors, `init` and `deinit` blocks, destructors, operators and indexers belongs to no function. In one Swift library that is 789 blocks | Kotlin, C#, Swift, PHP, Java initialiser blocks | Found while building |
| A22 | Macros that act (`error!`, `sqlx::query!`) are not calls | Rust | Effect samples |
| A23 | `exit(2)` is not recorded; an object built in place (`std::thread t(work)`) loses its type | PHP; C++ | Effect samples |
| A24 | A private key is redacted only up to its first line, so the start of the key itself is stored | All | Found on a real repository |
| A25 | Expressions in component markup (`@click="save()"`, `{#if ...}`) and `<script>` blocks inside server-side templates | JS, TS | Found while building |

### B. Effects that are only raw text today

The call text is stored, but nothing says what it does. Each needs a named effect, in all 13 languages wherever the ecosystem has it.

| # | Effect | Recorded as |
| --- | --- | --- |
| B1 | Database read, write, delete, raw SQL, through drivers and ORMs | operation and table |
| B2 | Transactions, isolation level, row locks | scope and the effects inside it |
| B3 | Cache read, write, delete, expiry | key pattern and TTL |
| B4 | HTTP call settings: timeout, retries, redirects, certificate checking, auth header present | attached to the mapped call |
| B5 | RPC, GraphQL and websocket calls and sends | operation |
| B6 | Events and queues: publish, consume, acknowledge, retry, dead letter | topic and options |
| B7 | File and object-storage read, write, delete, permissions | path pattern or bucket |
| B8 | Processes and shell commands | program, and whether a shell is used |
| B9 | Email, SMS, push, payment and model-provider calls | service and operation |
| B10 | Access checks: login, role, ownership, tenant, CSRF, CORS, rate limits | kind and the condition |
| B11 | Input rules: required fields, types, ranges, patterns, size limits | field and rule |
| B12 | Responses: status, body fields, headers, cookies and their flags, redirects | per outcome |
| B13 | Errors: raised, returned, swallowed, translated, retried | type and handling |
| B14 | Cryptography, hashing, randomness, token lifetime, deserialisation, dynamic code | algorithm or option |
| B15 | Logging, metrics and traces, including fields that look sensitive | level and field names |
| B16 | Feature flags and environment-dependent behaviour | flag, default and the branch it controls |
| B17 | Concurrency: threads, tasks, pools and their limits, sleeps | kind and limit |
| B18 | Process exit codes and signals | code |
| B19 | Shared in-memory state written outside the function | target |

### C. Starting points

Routes, GraphQL and RPC contracts are mapped. These are not listed as starting points anywhere:

| # | Starting point |
| --- | --- |
| C1 | Command-line commands, options and arguments |
| C2 | Background jobs and their retry, timeout and concurrency settings |
| C3 | Schedules, in code, in Kubernetes `CronJob` and in CI |
| C4 | Queue and event consumers, joined to their handler |
| C5 | Cloud function handlers and their triggers |
| C6 | `main`, package scripts and installed binaries |
| C7 | Startup, shutdown, signal and framework lifecycle hooks; model hooks such as `after_save` |
| C8 | Implementations behind GraphQL and RPC contracts, joined to the contract |
| C9 | Websocket message handlers |
| C10 | Exported functions of a library |
| C11 | Database triggers, functions and scheduled jobs |
| C12 | Interface event handlers (a component's click or submit) that start a request |

Middleware, filters and group-level or global security configuration run before a starting point and belong to it. PR 1954 lists the
known holes (Spring security configuration, PHP route groups, Rust and Go router wrappers); closing them is part of this work.

### D. Existing mappers with holes

| # | Gap | Source |
| --- | --- | --- |
| D1 | Kotlin `RestTemplate` calls are missed, as a constructor parameter and as a property. The other languages find a declared client | Matrix |
| D6 | A call is reported because of its method name: `client.post("job")` on an unknown object in Python and TypeScript | Matrix |
| D2 | Kafka publishing is missed in Go (topic on the writer), Rust, Swift, C and C++. In all, 8 of 46 publishes and consumes in the samples are found | Matrix |
| D7 | In a file that mentions a broker, any call named `send` or `publish` counts: a lookalike is reported in 10 of 13 languages | Matrix |
| D3 | Only Kafka, RabbitMQ, Redis and NATS are known. Missing: SQS, SNS, EventBridge, Google Pub/Sub, Azure Service Bus, MQTT, database-backed queues, in-process events | Read |
| D4 | A file with two broker libraries is skipped | Probe |
| D5 | Production calls are sometimes linked to a definition in a test file | Probe (Go) |

### E. Behaviour set outside code

| # | Gap | Today |
| --- | --- | --- |
| E1 | Kubernetes: image, replicas, limits, probes, ports, security context, service exposure, network rules | File path only |
| E2 | Terraform: resource settings such as public access, encryption and ingress | File path and references |
| E3 | Dockerfile and Compose: base image, user, ports, command, mounts | Compose service names only |
| E4 | CI workflows: triggers, permissions, deploy steps | Variable names only |
| E5 | Application config (`application.yml`, `appsettings.json`, `.env`, TOML, JSON): the values | Names, for some formats |
| E6 | Database: tables from a plain `schema.sql`, and views, triggers, functions, row policies and grants | Tables from migrations |
| E7 | Dependency version and lockfile changes, as "this now runs version X" | Vulnerabilities only; reuse the inventory in PR 1937 |
| E8 | API contracts (OpenAPI, protobuf, GraphQL): a field removed or made required | Operations only |
| E9 | Helm values and reverse-proxy or gateway rules | Not read |

### F. Comparison

Today's snapshot comparison covers secrets, vulnerabilities, static findings, layer violations, cycles, signatures and whether an
endpoint exists. It does not compare anything in A to E, nor tables, environment variables, HTTP calls, events or error handling, which are
already mapped (F1). It also needs rename and move handling for functions (F2), formatting-proof conditions (F3) and a
"cannot tell" state (F4).

## Approaches considered

1. **One shared effects layer on function facts (chosen).** The extractor records raw structure; one rule table per language turns it into
   named effects; one index holds effects and starting points. The diff, MCP tools and dashboard read the same thing. It costs more
   up front.
2. **Extend each scanner separately.** Quicker to start, but 13 languages times about 40 patterns becomes hundreds of unrelated fixes with
   results that do not line up.
3. **Compare raw call text, with no named effects.** This is the throwaway version. It works on clean cases, but cannot say "writes table X"
   and is noisy on refactors.

## Design

### 1. Extraction (closes A)

`function_facts` stays the only place that walks syntax trees. Its records gain:

- `Setting(line, target, key, value)`: assignments and literal options, so `client.timeout = 30`, `{timeout: 30}` and `timeout=30` become the same fact.
- `Condition(line, text, normal_form, exits)`: every condition. Guards remain the exiting ones.
- `Call.context`: the full chain of conditions, plus loop, transaction, lock, cleanup, `try` and async markers.
- `ErrorFact(line, type, how)` where `how` is raised, returned, swallowed, translated or retried.
- A `<module>` function per file for top-level code. The call graph already uses that name for module-level callers.
- `completeness` per function: complete, or the reasons it is not (cut, parse error, unresolved calls, dynamic code).

Text that is cut keeps a hash of the full text, so a change past the cut is still seen. Credential redaction runs before anything is
stored or hashed, so two versions that differ only in a credential have the same facts. For the diff to say "value changed" it has to compare
the two sources in memory; it never says what the value was.

### 2. Effects (closes B and D)

```text
Effect(kind, operation, target, settings, file, line, function, context, confidence, rule)
```

A rule is data, not code: language, library, the call or annotation shape, and how to read the operation, target and settings. Rules are
grounded: a match needs the library's import or the receiver's declared type for `exact`. A match on name alone is `inferred`, and a
target that is computed is `dynamic`. Existing HTTP and event mappers feed the same record through an adapter and are not rewritten.

Table names come from the ORM model where there is one (`Ledger` to `ledger`), and from the existing SQL parser for raw SQL.

### 3. Starting points (closes C)

```text
EntryPoint(kind, identity, handler, registered_at, settings, before, confidence)
```

`identity` is what a person would call it (`POST /refunds`, `job nightly`, `command purge`) and stays stable when the handler is renamed
or moved. `before` lists the middleware and checks that run first. Existing endpoint evidence is one source among several.

### 4. Configuration (closes E)

Readers for each format produce `Setting` records with a file and a dotted path. Values are stored unless the name or shape is a
credential's, in which case only the name is. Rendering of templates (Helm, Terraform expressions) is not attempted; those values are `dynamic`.

### 5. Storage and surfaces

- New versioned tables in `.aletheore/graph.db`, keyed by content hash so unchanged files are not re-read.
- `air.json` gets starting points, effect counts and coverage, not every effect, to keep it small. This takes one schema version, agreed with
  PRs 1942 and 1945, which both claim 0.25.0.
- `aletheore behavior <route, job, command, file or function>` prints a card; an MCP tool returns the same; the dashboard shows it on the map.
- No third-party scanner name appears in any output.

### 6. Behavior diff (closes F)

1. Match starting points in the two versions by identity, then functions by name (`model.paired`, which also tells overloads and callbacks
   with one name apart), then by moved or renamed body.
2. For each, collect effects, checks and errors over every reachable function, excluding test code.
3. Compare normalised facts. Formatting, trailing commas, quote style and a renamed local do not count. Two conditions that differ only in wording
   are shown as "changed", never as one removed and one added.
4. Say "removed" only when both sides are complete along the path. Otherwise say "could not confirm", with the reason.
5. Rank access checks, data writes, external calls and errors first. Show a change shared by many starting points once, with a count.

It appears as a section at the top of the existing pull request comment, in `aletheore diff --behavior`, in JSON and in the MCP change-impact answer. The
section is left out when there is nothing to say. Exported functions with no known starting point are compared directly, so libraries are covered.

## How we know it is complete

- **Construct matrix.** One fixture per construct per language, with a planted marker. Each cell is found, or marked "does not exist in this language"
  with a reason. CI fails on any other result.
- **Effect matrix.** For each effect kind, language and supported library: one real use that must be found and one lookalike that must not. The list of
  supported libraries is published in the docs.
- **Real repositories.** Two per language, chosen before the rules are written, labelled by hand and not used while writing rules. Target: 95% of reported
  effects right and 85% of labelled effects found, per language. A miss is published, not averaged away.
- **Diff on real history.** Formatting-only commits give no output. On a held-out set of commits, at least 95% of "removed check" lines are right.
- **Speed.** At most 10% on top of a scan with function facts, measured on the same repositories.

The targets are proposals. They are floors that later work may raise and not lower.

## Order of work

| Stage | Delivers | Finished when |
| --- | --- | --- |
| 0 | Both matrices, the labelled repositories, every "check" row settled | The gap register is final and each gap has a failing test |
| 1 | Extraction (A), one pull request per group of constructs, all 13 languages in each | Construct matrix passes |
| 2 | Effects and starting points (B, C, D): access checks, database, HTTP, errors and jobs first, then the rest | Effect matrix and accuracy targets pass |
| 3 | Configuration, infrastructure, schema and contracts (E) | Fixtures for every format pass |
| 4 | Behavior diff (F) | Diff targets pass on held-out commits |

A pull request covers all 13 languages for its pattern, so no language is left behind. The diff is not shown to users before stage 4 passes, and then
starts behind a setting.

Open pull requests that overlap: 1945 and 1954 (route evidence and auth) should merge before stage 2, and 1937 (dependency inventory) before stage 3. 1962 and
2041 (guard and argument flow) can feed B10 and are not required.

## Known limits

These cannot be settled by reading code, and are reported as "cannot tell" where they occur: reflection and dynamic dispatch, names built at run time, generated
code that is not checked in, values supplied only at deploy time, behaviour inside third-party libraries, and remote flag values.

## Left to the builder

Exact table layout, rule file format, card wording, and how starting points are grouped in the pull request comment.
