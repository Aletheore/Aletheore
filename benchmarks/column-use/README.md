# Column use: how it was measured

`run.py` measures `aletheore.column_use` on real apps. The rules were frozen at commit `9496d195f`. The random seed
(`20261224`) and the judging rules below were committed before any of the new apps was cloned.

The rules had been frozen once before, at `bffe5f46f`. A code review then found ordinary refactors that were wrongly called "still used", so the
first run was stopped and the rules changed. By then zulip and saleor were cloned, and only zulip's links and columns had been read (13 of 13 and
5 of 5 right). Nothing seen there led to a change.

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

## Results, 2026-12-24

| | Links right | Clearly used columns found | Drop commits checked | Columns dropped | Reports | Real |
| --- | --- | --- | --- | --- | --- | --- |
| zulip | 13 of 13 | 5 of 5 | 40 of 102 | 42 | 1 | 0 |
| saleor | 12 of 13 | 4 of 5 | 40 of 77 | 110 | 16 | 5 |
| redash | 12 of 12 | 3 of 4 | 5 of 5 | 7 | 3 | 0 |
| superset | 13 of 13 | 0 of 2 | 22 of 22 | 25 | 1 | 0 |
| forem | 12 of 12 | 2 of 6 | 40 of 54 | 137 | 6 | 1 |
| chatwoot | 12 of 12 | 8 of 8 | 28 of 28 | 42 | 1 | 0 |
| firefly-iii | 12 of 12 | 3 of 3 | 10 of 10 | 24 | 1 | 0 |
| snipe-it | 12 of 12 | 9 of 9 | 8 of 8 | 16 | 4 | 4 |
| **All** | **98 of 99** | **34 of 42 (81%)** | **193** | **403** | **33** | **10 (30%)** |

1. **Links: passed.** redash has only 12 links, so the sample is 99. The wrong one is an example file for a lint rule in saleor.
2. **Columns: passed.** The eight misses: values passed through a dictionary (saleor `billing_address_2`, forem `lead_submissions.email`), objects whose
   class nothing shows (forem `tweets`, two columns), a delegate (forem `display_announcements`), tables that no model class stands for (superset, two
   columns), and a class named through its module (redash `org_id`, since fixed, see below). Only 1 table was found in redash and 12 in superset, so for those two the numbers cover a
   small part of the app.
3. **Dropped columns: failed.** Of the 33 reports, 10 are real, 10 are harmless and 13 are wrong.
   - Real: saleor (`currency` on four tables, `company_name`), forem (`app_bundle`), snipe-it (`modelno`, `note`, `barcode_type`, `alt_barcode`).
   - Harmless: one-off data scripts that had already run (6), methods nothing calls (2), values that are set and ignored (2).
   - Wrong: a computed field or a mapped attribute kept the old name over a new column (10), the column was dropped and made again in one migration
     (2), the line used another class because of a wrong type hint (1).

So the query and the MCP tool ship, and `aletheore impact --diff` checks dropped columns only with `--check-columns`.

Limits of this measurement: one person judged it, and knew which answers came from the tool for links and reports. The columns were judged before the
tool was run on them. While measuring, `run.py` was changed once: it stopped on the first commit of a repository, which has no parent, so that commit
is now left out.

**Changed after the measurement.** The redash miss turned out to be a general gap: `models.User.objects.filter(...)`, where `models` is an imported
module, was not followed. It is now, and `import stripe` no longer matches a file called `stripe.py` inside a package. The table above is from before
this change. The change adds 587 lines in saleor and 16 in redash, and takes 3 wrong ones away in zulip. Of 40 random added lines, 40 were right. The
dropped-column reports were not measured again.

A second change after the measurement covers SQL subqueries, Alembic file order, Rails migrations in subfolders, and dropped columns in the project's
own SQL dialect. On ten apps, six gave the same lines as before. CTFd gained 100 lines, because 16 of its columns had been missing. Lobsters gained 3
and lost 1 wrong one, all in SQL subqueries. Solidus went from 0 to 2,510 lines and discourse from 23,855 to 30,296, because their migrations sit in
subfolders. Discourse also lost 185, a few of them right: two plugins have a model with the same name. These added lines were not judged as a sample.

On the slowest of the eight older apps, 4 of 20 columns took 5 to 7 seconds of processor time and the median took 2.6. The goal was under 5.
