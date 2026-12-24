# Which code uses a database column: design

Date: 2026-12-24. Status: approved. Builds on the `db/schema.rb` fix (PR 2147).

## Intent

When a change drops or renames a database column, show the code that still uses it, before it is merged.

```text
$ aletheore impact --diff --base master
dropped or renamed columns still used in code (1):
  users.mailing_list_enabled   renamed to mailing_list_mode in db/migrate/20140219183804_change_mailing_list_enabled.rb:3
    extras/email_parser.rb:35    User.where(:mailing_list_enabled => true,
```

That is a real commit in lobsters. It was fixed the next day, in a commit titled "fix fallout from mailing_list_enabled -> mailing_list_mode".

Today `impact --diff` on such a change says "callers (0 found)" and does not mention the column. Tested on a small Rails example whose
model still read the dropped column.

The same link answers a question at any time: `aletheore query column-use users.email`.

## Why it is worth building

A throwaway version was measured on eight public apps (Django, Alembic, Rails, Laravel):

- 95 of 100 reported uses were right, on four apps it had not been tuned on. All five errors came from guessing a model from a variable's name.
- 54 of 69 columns that code clearly used got a correct report (78%). Text search for the column name was right 35% of the time.
- In 112 real commits that dropped or renamed a column, 9 (8%) left code that would fail or misbehave. Fixes took from the same day to 52 days
  where a clear fix was found; two lines stayed for four months or more.
- It reported 18 commits: 9 real problems, 4 harmless leftovers, 5 false alarms. That is too noisy, and is the main thing to improve.

One reader judged these by reading code, not running it. Leftovers the tool missed were not counted.

## Goals

1. `impact --diff` lists columns the change drops or renames that code still uses. The MCP change-impact tool gets the same answer.
2. `query column-use TABLE.COLUMN` lists every use found, with file, line, how it was linked and how sure that is. Also over MCP.
3. Fewer false alarms than the throwaway version (marks below).

## Non-goals

- Other database tools (Prisma, Entity Framework, JPA, TypeORM, GORM...). The database map does not read their schemas yet, so there is nothing
  to link to. Version one covers Python, Ruby and PHP through Django, Alembic with SQLAlchemy, Rails and Laravel.
- Uses inside raw SQL strings, beyond `table.column` names in query calls.
- Dropped tables, changed column types, columns no code uses.
- Deploy order: a column dropped while the previous release is still running.
- Failing a build. The result is information.

## What would make this a failure

- Calling a column "still used" when a method of the same name has replaced it.
- Saying nothing when it could not look. Unreadable migrations and unknown models are reported as limits, not as "no uses".

## Approaches

1. **Work it out when asked (recommended).** Read the model files and the files that contain the column's name, then link. Scans do not get slower,
   the evidence format does not change, and the answer matches the code being changed.
2. Store every use at scan time. Faster to query, and could feed the dashboard. But the throwaway version needed 1 to 14 seconds per app and gave
   13,087 rows on monica. A scan made after the drop no longer knows the column, so the diff would need approach 1 anyway.
3. Text search for the name. Simple, but wrong about two times in three.

## Design

**Which columns.** From migration files the diff adds, using the migration readers we already have. A rename counts as dropping the old name.
Only the forward direction of a migration counts. A column still in the schema after the change is left out. The dropped column is put back into
the schema in memory so its uses can be linked.

**Which code.** The files as they are on disk. With `--base` and uncommitted edits, the output says so. Migrations, tests, seeds and vendored code are left out, and the output says so.

**Linking.** A use needs a model tied to the table, by explicit table name or framework naming rule. Then:

| Link | Example | Shown as |
| --- | --- | --- |
| Query on the model | `User.where(nick: x)`, `Check.objects.filter(enabled=True)` | still used |
| Known object | `self.nick` in the model, a variable assigned from a model query | still used |
| Relation | `account.owner.nick`, when the starting model is known | still used |
| Variable name only | `user.nick`, where nothing shows what `user` is | possibly used |

A use also moves to "possibly used" when the model, its parents or its mixins define a method, property, accessor or money helper with the column's
name, or the name is a local variable there. This rule is aimed at four of the five false alarms. It has not been tested.

`impact` shows "still used" in full, and "possibly used" as a count with up to 5 examples. `query` shows both in full, up to the normal page limit.
Risk goes up only for "still used".

**Where it lives.** A new package, `aletheore/column_use/`: `models.py` (models, tables, relations), `link.py` (uses), `dropped.py` (columns a diff
drops). Each is testable alone. `change_impact.py`, `query.py` and the MCP server only call it. The throwaway code is a reference for the rules
and is not copied in.

**When something goes wrong.** One unreadable file is skipped and counted. An error in this step never fails `impact`; it is reported under limits.

## Measurement

All eight earlier apps have now been seen, so they are for tuning and regression only. Two new apps per framework are named here before any rule
is written:

| Framework | Apps |
| --- | --- |
| Django | zulip/zulip, saleor/saleor |
| Alembic | getredash/redash, apache/superset |
| Rails | forem/forem, chatwoot/chatwoot |
| Laravel | firefly-iii/firefly-iii, grokability/snipe-it |

Marks, on the new apps, first run with the rules frozen:

1. At least 90 of 100 random "still used" links are right.
2. At least 60% of columns that code clearly uses get a correct "still used" link. This is lower than the 71% measured without name guesses,
   because the new rule also moves some correct links to "possibly".
3. On real commits that drop a column, at least two in three "still used" reports are real problems. With fewer than 10 reports the answer is
   "not enough data", not a pass.

And on the old apps: at least 5 of the 9 known problems are "still used" and all 9 appear in one list or the other; at most 1 of the 5 false alarms
is "still used". One column takes under 5 seconds on monica, the slowest app.

If mark 1 fails, nothing ships. If only 2 or 3 fails, `query column-use` ships and the `impact` warning stays off by default. Numbers are published
either way.

## Left to the builder

Wording, the lists of query methods per framework, and row order.

## Outcome

Measured on the eight new apps on 2026-12-24. Mark 1 passed (98 of 99), mark 2 passed (34 of 42, 81%), mark 3 failed (10 of 33 reports real). By the
rule above, the query and the MCP tool ship, and `impact` checks dropped columns only with `--check-columns`. On the old apps, 6 of 9 known problems are
"still used", all 9 are listed, and none of the 5 false alarms is "still used". The speed goal was missed for 4 of 20 columns on monica (5 to 7
seconds). Details: `benchmarks/column-use/README.md`.
