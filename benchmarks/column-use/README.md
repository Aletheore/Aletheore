# Column use: how it was measured

`run.py` measures `aletheore.column_use` on real apps. The rules were frozen at commit `9496d195f`. This page, the random seed (`20261224`) and
the judging rules below were committed before any of the new apps was cloned.

The rules had been frozen once before, at `bffe5f46f`. A code review then found ordinary refactors that were wrongly called "still used", so the
first run was stopped and the rules changed. Only zulip's links and columns had been read by then (13 of 13 and 5 of 5 right), and nothing seen there
led to a change.

## Judging rules

New apps: zulip, saleor (Django); redash, superset (Alembic); forem, chatwoot (Rails); firefly-iii, snipe-it (Laravel).

1. **Links.** 13 random "still used" links from each of the first four apps and 12 from each of the others, 100 in all. A link is right when that line
   reads, writes, filters or names that column of that table. A foreign key counts when the line uses the relation the key holds. Pass: 90.
2. **Columns.** 10 random columns per app, leaving out `id` and timestamps. From the text hits alone, before running the tool on them, a column is
   *clearly used* when a line outside its own definition reads, writes or filters it on that table. A column counts as found when it has a "still
   used" link that is right. Pass: 60% of the clearly used columns.
3. **Dropped columns.** Up to 40 random commits per app that drop or rename a column. A report is one dropped column with at least one "still used"
   link. It is real when at least one of those lines would fail or give a wrong result after the change. Leftover dead code is counted apart and is
   not real. Pass: two in three reports are real. Fewer than 10 reports is not enough data.
