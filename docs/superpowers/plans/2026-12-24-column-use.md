# Which code uses a database column: implementation plan

**Goal:** `aletheore impact --diff` names columns a change drops or renames that code still uses, and `aletheore query column-use TABLE.COLUMN`
lists every use.

**Architecture:** a new package, `aletheore/column_use/`, works everything out when asked: read the schema, find the models, link one or more
columns to code. Scans and the evidence format do not change. `change_impact.py`, `cli.py` and `mcp_server.py` only call it.

**Tech stack:** Python, the tree-sitter grammars already required (Python, Ruby, PHP), `extract_schema` and the migration readers in
`orm_migrations.py`. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-24-column-use-design.md`

## Global constraints

- No model, no network. An error in this package never fails `impact`; it becomes a line under `limits`.
- Django, Alembic with SQLAlchemy, Rails and Laravel only.
- "Still used" is for links by query, known object or relation. A guess from a variable's name is always "possibly used".
- Nothing is called unused. Output says what was not looked at: migrations, tests, seeds, vendored code.
- One column under 5 seconds on monica. The throwaway version spends about 12 seconds there on finding models alone, so models must be found with a
  text pass first and only the files that hold them parsed.
- The throwaway code (`~/work/column-use-2026-12-24/link.py`) shows which rules worked. It is not copied in.
- The new test apps are not cloned or read before task 6.
- Tests first in every task. Commits are signed off.

## Review focus

- A column dropped in one migration and added back in a later one in the same change: not reported. (Task 1)
- `down` in Laravel and Rails, `downgrade` in Alembic: a drop there is not a drop. (Task 1)
- Two tables with the same column name: a use of `posts.title` is never reported for `pages.title`. (Task 3)
- Classes that inherit from each other in a loop, and files that do not parse: the answer still comes back, with the skipped files counted. (Task 2)
- `query column-use` with an unknown table, an unknown column or no dot: an error that names the closest match, not an empty list. (Task 5)

---

### Task 1: columns a diff drops

**Files:** create `src/aletheore/column_use/__init__.py` (empty for now), `src/aletheore/column_use/dropped.py`; test
`src/tests/test_column_use_dropped.py`.

**Interfaces**

- Consumes: `FileChange` (`diff_symbols.py`), `django_events_from_source`, `alembic_events_from_source`, `rails_events_from_source`,
  `laravel_events_from_source`, `looks_like_django_migration`, `sql_events_from_text`, `_detect_migration_directories`.
- Produces: `DroppedColumn(table: str, column: str, renamed_to: str | None, file: str, line: int)`, a frozen dataclass, and
  `dropped_columns(repo: Path, changes: Sequence[FileChange], schema: dict) -> tuple[list[DroppedColumn], list[str]]`; the second value is limits.

- [ ] Write tests, one small repository each. Expected `(table, column, renamed_to)`:
  - Django `RemoveField("check", "enabled")` in app `api`: `("api_check", "enabled", None)`; `RenameField`: old name, with `renamed_to` set.
  - Alembic `op.drop_column("users", "nick")` in `upgrade`: reported. In `downgrade`: `[]`.
  - Rails `remove_column :users, :nick, :string` and `rename_column :users, :a, :b`: reported. `remove_column` in `def down`: `[]`.
  - Laravel `$table->dropColumn('extra')` in `up`: reported. In `down`: `[]`.
  - `.sql` with `ALTER TABLE users DROP COLUMN nick;`: reported.
  - Dropped, then added back in a second new migration: `[]`. Table created in the same change, or dropped as a whole: `[]`.
  - Only a modified, not added, migration file: `[]`, with one limit that names the file.
  - A new migration that cannot be read: `[]`, with one limit that names the file.
- [ ] Run `python3.12 -m pytest -q tests/test_column_use_dropped.py` from `src`; they fail on the missing module.
- [ ] Implement. Only files with status `added` inside a detected migration directory are read. Use events `remove_column` (`name`) and
  `rename_column` (`old_name`, `new_name`). Leave out a column that `schema`, the schema after the change, still has.
- [ ] Run the tests; all pass. Commit `feat: find the columns a change drops`.

### Task 2: models and their tables

**Files:** create `src/aletheore/column_use/models.py`; test `src/tests/test_column_use_models.py`.

**Interfaces**

- Produces:
  - `SourceFile(path: str, language: str, source: bytes)` with a cached `root` that parses on first use. `language` is `python`, `ruby`, `php`,
    `erb`, `blade` or `html`.
  - `code_files(repo: Path) -> tuple[list[SourceFile], list[str]]`, sorted by path; the second value is files that could not be read.
  - `Model(name: str, file: str, table: str, columns: set[str], one: dict[str, str], many: dict[str, str], members: set[str])`. `one` and `many`
    map a relation's name to a model's name. `members` holds methods, properties, accessors and money helpers, inherited ones included.
  - `find_models(files: Sequence[SourceFile], schema: dict) -> dict[str, Model]`, by class name.

- [ ] Write tests:
  - Table names: Django `Check` in app `api` gives `api_check`; `Meta.db_table`, `__tablename__`, `self.table_name =` and `$table` win over the
    naming rule; Rails `Category` gives `categories`; Laravel `PageRevision` gives `page_revisions`; a child class takes its parent's table.
  - Relations: `ForeignKey` with `related_name`, `relationship()`, `belongs_to` with `class_name:`, `hasMany(Page::class)`.
  - `members`: a Python `@property`, a Ruby `def`, `attr_accessor`, `monetize :balance_cents` (adds `balance`), a PHP `getNameAttribute`
    (adds `name`), and a method from an included Ruby module and a PHP trait.
  - Two classes with the same name and different tables: neither is returned. Classes that inherit in a loop: returns.
  - Files under `migrations`, `tests`, `spec`, `node_modules`, `vendor`, `seeders`: not in `code_files`.
  - Only model files are parsed: with one model and 50 plain classes, `root` was read for one file.
- [ ] Run them; they fail. Implement: a regular expression collects every class with its bases and mixins, the set grows from the known framework
  base classes and explicit table names, and only those files and their mixins are parsed.
- [ ] Run; all pass. Commit `feat: match models to database tables`.

### Task 3: linking columns to code

**Files:** create `src/aletheore/column_use/link.py`; test `src/tests/test_column_use_link.py`.

**Interfaces**

- Consumes: `SourceFile`, `Model` from task 2.
- Produces: `Use(table: str, column: str, file: str, line: int, text: str, link: str, certainty: str)`. `link` is `query`, `object`, `relation` or
  `name`; `certainty` is `used` or `possible`. And
  `link_columns(files: Sequence[SourceFile], models: dict[str, Model], wanted: set[tuple[str, str]]) -> list[Use]`, sorted by file and line, one
  row per table, column and line, keeping the surer one.

- [ ] Write tests. Each row is a file and the `(link, certainty)` it must give for the wanted column:

| Code | Result |
| --- | --- |
| `Check.objects.filter(enabled=True)`, `filter(owner__email=x)` for `users.email` | `query`, `used` |
| `session.query(User).filter(User.nick == x)`, `User(nick=x)` | `query`, `used` |
| `User.where(:nick => x)`, `order("users.nick desc")` | `query`, `used` |
| `Activity::query()->where('extra', $x)` | `query`, `used` |
| `self.nick` in the model; `u = User.find(1)` then `u.nick`; `$u->nick` on a parameter typed `User $u` | `object`, `used` |
| `account.owner.nick` where `account` comes from `Account.find` | `relation`, `used` |
| `user.nick` with nothing showing what `user` is, also in `.erb`, `.blade.php` and Django templates | `name`, `possible` |
| `self.nick` where the model, a parent or a mixin defines `nick` | `object`, `possible` |
| `nick = 1` then a bare `nick` in a Ruby model method | no row |
| `page.title` from `Page.find`, wanted `posts.title` | no row |
| `config.nick`, `'nick'` as a plain string or an array key on an unknown value | no row |

- [ ] Run them; they fail. Implement one small expression form shared by the three languages, a per-function table of variable types, and the
  rules above. Visit only files whose text holds the column's name, or its name without `_id`.
- [ ] Run; all pass. Commit `feat: link database columns to the code that uses them`.

### Task 4: `impact --diff`

**Files:** modify `src/aletheore/column_use/__init__.py`, `src/aletheore/change_impact.py` (`change_impact`, `risk_summary`), `src/aletheore/cli.py`
(`_print_impact`); test `src/tests/test_column_use_impact.py`.

**Interfaces**

- Produces, in `column_use/__init__.py`:
  `dropped_column_uses(repo: Path, changes: Sequence[FileChange]) -> dict` returning
  `{"columns": [{"table", "column", "renamed_to", "file", "line", "used": [Use as dict], "possible": [first 5], "possible_total": int}], "limits": [str]}`.
- `change_impact` result gains `dropped_columns`: that `columns` list, or `[]`. Its limits join `limits`.

- [ ] Write tests on a git repository like the lobsters commit:
  - the result names `users.mailing_list_enabled`, `renamed_to` `mailing_list_mode`, and the line in `email_parser.rb`;
  - printed text has `dropped or renamed columns still used in code (1):`, and nothing about columns when the diff drops none;
  - a "used" row gives a `severity`, `high` risk reason; only "possible" rows leave the risk level unchanged;
  - `dropped_column_uses` raising `ValueError` still gives a full impact result, with one limit saying the column check failed;
  - with `--base` and uncommitted edits to code files, one limit says the code was read from the working tree;
  - a diff with no migration does no schema or model work (`extract_schema` is not called).
- [ ] Run them; they fail. Implement: read the schema after the change, find the drops, put each dropped column back on its table in memory, then link.
- [ ] Run these and `tests/test_change_impact*.py`; all pass. Commit `feat: impact lists dropped columns that code still uses`.

### Task 5: `query column-use` and MCP

**Files:** modify `column_use/__init__.py`, `cli.py` (`QUERY_KIND_GROUPS` "Runtime", `_query`, the prompt text beside `facts`), `mcp_server.py`,
`code_graph/mcp_coverage.py`, `docs/README.md`, `src/README.md`, `CHANGELOG.md`; create `docs/column-use.md`; test
`src/tests/test_column_use_query.py`, and the tool counts and size budget in `test_mcp_server.py` and `test_dashboard.py`.

**Interfaces**

- Produces: `column_use(repo: Path, target: str) -> dict` returning `{"table", "column", "used": [...], "possible": [...], "limits": [str]}`. It raises
  `ColumnUseError(ValueError)` for a bad target.
- MCP tool `aletheore_column_use(column: str) -> str`, read-only, paged like the other large results.

- [ ] Write tests: `users.email` gives its uses; `users` (no dot), `user.email` and `users.emial` each fail with exit code 1 and a message naming the
  closest match; a repository with no migrations says the schema could not be read; the MCP tool gives the same rows.
- [ ] Run them; they fail. Implement. The kind is handled beside `search-codebase` in `_query`, because `QUERY_FUNCTIONS` get only the evidence and
  this needs the code.
- [ ] Run these plus `test_query.py`, `test_mcp_server.py`, `test_dashboard.py`, `test_docs_reference.py`, `test_cli_surface_gaps.py`. Compare
  failures with the branch point, where three `test_mcp_server.py` tests already fail on this machine. Commit `feat: query and MCP tool for column use`.

### Task 6: measure, then decide what ships

**Files:** create `benchmarks/column-use/run.py`, `benchmarks/column-use/README.md`; modify the spec (an "Outcome" part).

- [ ] Old apps first, for tuning. Replay the 18 judged commits: at least 5 of the 9 known problems are "used" and all 9 appear in one list or the
  other; at most 1 of the 5 false alarms is "used". `users.email`-style lookups on monica: under 5 seconds for each of 20 random columns.
- [ ] Freeze: commit, and record the commit in `benchmarks/column-use/README.md`. Fix the random seed and the judging rules in the same commit.
- [ ] Check free disk space, then clone the eight new apps named in the spec, one at a time, and delete only clones made here.
- [ ] Mark 1: 100 random "used" links, spread evenly over the apps, read in source. At least 90 right.
- [ ] Mark 2: columns that code clearly uses, picked before looking at the tool's answer. At least 60% get a correct "used" link.
- [ ] Mark 3: every real commit that drops or renames a column, up to 40 per app picked with the fixed seed. At least two in three "used" reports are
  real problems; under 10 reports is "not enough data".
- [ ] Apply the spec's rule. Mark 1 fails: nothing ships. Only 2 or 3 fails, or 3 lacks data: `query column-use` ships and the `impact` step is off
  unless `--check-columns` is given.
- [ ] Write the numbers and limits, including the misses, in the README, the spec and `docs/column-use.md`. Commit.

### Task 7: final check

- [ ] Full test suite, in parallel parts, on this branch and on its branch point; no new failures. Linter clean on changed files.
- [ ] Run the real command on the lobsters commit from the spec and compare with the example in it.
- [ ] One fresh review of the whole branch; fix what is real. Report. Push or open a PR only when asked.
