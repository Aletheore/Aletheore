# Column use

Before you drop or rename a database column, you want to know what still uses it. A text search for `name` or `status` gives you hundreds of lines
about other things. Column use follows the models instead: which class stands for the table, which variables hold an object of that class, and which
relations lead to one.

```text
aletheore query column-use users.nick
```

The MCP tool is `aletheore_column_use`, with `column` as `users.nick`. No scan is needed: it reads the migrations and the code as they are on disk
each time. It works for Django, SQLAlchemy with Alembic, Rails, and Laravel.

## The two lists

| | Example | Listed as |
| --- | --- | --- |
| A query on the model | `User.where(nick: x)`, `Check.objects.filter(enabled=True)` | used |
| An object of the model | `self.nick` in the model, `u = User.find(1)` then `u.nick`, a typed parameter | used |
| A relation from either | `account.owner.nick` | used |
| Only the name fits | `user.nick` where nothing shows what `user` is; most uses in templates | possible |

A use also moves to `possible` when the model, a parent or a mixin has its own method, property or accessor with the column's name, because then the
line may not reach the column.

Foreign keys are found through their relation: `account.owner` is a use of `accounts.owner_id`.

## Columns a change drops

`aletheore impact --diff --check-columns` runs the same search for each column that the change drops or renames. It is off by default: on 193 real
commits in eight apps, 10 of its 33 reports were real problems, 10 were leftover code, and 13 were wrong. The usual wrong report is a column replaced
by a computed field with the same name. Read each report before you act on it. Without the flag, `dropped_columns` in the JSON is `null`, which means
that nothing was checked.

## How well it works

On eight apps that were not used to write the rules, 98 of 99 random `used` lines were right, and 34 of 42 columns that the code clearly uses had at
least one correct `used` line. Method and misses: [`benchmarks/column-use`](../benchmarks/column-use/README.md).

## What it does not see

- Raw SQL in strings, except `table.column` inside a query call.
- Form fields, serializer and schema classes, strong-parameter lists, and column names built at run time.
- JavaScript and TypeScript code, and `.haml`, `.slim` and `.twig` templates. The answer says how many such templates were left out.
- Migrations, tests, seeds and vendored code, on purpose.
- Custom manager methods, such as `User.objects.create_user(nick=x)`, and values passed through a dictionary.
- In SQLAlchemy and Laravel, a model that still names the column in its own field list, `$fillable` or `$casts`.
- Tables that no migration or schema file creates.
- Two models with the same class name on different tables: both are left out. In Rails, if only one of them is outside any namespace, that one is
  kept.
- In an SQL subquery, a column written without its table when the subquery reads a table we do not know, or two tables that both have the column.
- Rails migrations in folders called `test`, `spec`, `fixtures`, `templates` or `vendor`, which belong to test apps and generators.

So an empty answer means that no use was found. It does not prove that nothing uses the column.
