"""Which columns a change drops or renames, read from the migrations it adds."""

import pytest

from aletheore.column_use.dropped import DroppedColumn, dropped_columns
from aletheore.diff_symbols import FileChange, Hunk
from aletheore.scanner.detect import _detect_migration_directories
from aletheore.schema_map import extract_schema


def write(repo, files):
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def drops(repo, old, new, status="added"):
    """Write both sets of files, call `new` the change, and return its dropped columns and limits."""
    write(repo, {**old, **new})
    changes = [FileChange(name, None if status == "added" else name, status, [Hunk(0, 0, 1, 1)]) for name in new]
    schema = extract_schema(repo, [d["path"] for d in _detect_migration_directories(repo)])
    found, limits = dropped_columns(repo, changes, schema)
    return [(d.table, d.column, d.renamed_to) for d in found], limits


def django(operations):
    return f"from django.db import migrations, models\n\nclass Migration(migrations.Migration):\n    operations = [\n{operations}\n    ]\n"


DJANGO = {"api/migrations/0001_initial.py": django(
    '        migrations.CreateModel(name="Check", fields=[("id", models.AutoField(primary_key=True)),'
    ' ("enabled", models.BooleanField()), ("nick", models.CharField(max_length=9))]),')}


def alembic(up, down="pass", revision="b", before="a"):
    return (f'from alembic import op\nimport sqlalchemy as sa\nrevision = "{revision}"\ndown_revision = "{before}"\n\n'
            f"def upgrade():\n    {up}\n\ndef downgrade():\n    {down}\n")


ALEMBIC = {"migrations/versions/a_users.py": alembic(
    'op.create_table("users", sa.Column("id", sa.Integer()), sa.Column("nick", sa.String()))', revision="a", before="")}


def rails(body, name="Change", method="change"):
    return f"class {name} < ActiveRecord::Migration[7.0]\n  def {method}\n    {body}\n  end\nend\n"


RAILS = {"db/migrate/20240101000000_create_users.rb": rails("create_table :users do |t|\n      t.string :nick\n      t.string :email\n    end")}


def laravel(up, down=""):
    return ("<?php\nreturn new class extends Migration {\n    public function up(): void {\n        " + up
            + "\n    }\n    public function down(): void {\n        " + down + "\n    }\n};\n")


def on_activities(statement):
    return "Schema::table('activities', function (Blueprint $table) { " + statement + " });"


LARAVEL = {"database/migrations/2020_01_01_000000_create.php": laravel(
    "Schema::create('activities', function (Blueprint $table) { $table->id(); $table->string('extra'); });")}

SQL = {"migrations/001.sql": "CREATE TABLE users (id int, nick text);\n"}


@pytest.mark.parametrize(("old", "new", "expected"), [
    (DJANGO, {"api/migrations/0002_x.py": django('        migrations.RemoveField(model_name="check", name="enabled"),')},
     ("api_check", "enabled", None)),
    (DJANGO, {"api/migrations/0002_x.py": django('        migrations.RenameField(model_name="check", old_name="nick", new_name="label"),')},
     ("api_check", "nick", "label")),
    (ALEMBIC, {"migrations/versions/b_x.py": alembic('op.drop_column("users", "nick")')}, ("users", "nick", None)),
    (RAILS, {"db/migrate/20240201000000_x.rb": rails("remove_column :users, :nick, :string")}, ("users", "nick", None)),
    (RAILS, {"db/migrate/20240201000000_x.rb": rails("rename_column :users, :nick, :label")}, ("users", "nick", "label")),
    (LARAVEL, {"database/migrations/2021_01_01_000000_x.php": laravel(on_activities("$table->dropColumn('extra');"))},
     ("activities", "extra", None)),
    (SQL, {"migrations/002.sql": "ALTER TABLE users DROP COLUMN nick;\n"}, ("users", "nick", None)),
], ids=["django-remove", "django-rename", "alembic", "rails-remove", "rails-rename", "laravel", "sql"])
def test_finds_the_dropped_column(tmp_path, old, new, expected):
    assert drops(tmp_path, old, new) == ([expected], [])


@pytest.mark.parametrize(("old", "new"), [
    (ALEMBIC, {"migrations/versions/b_x.py": alembic("pass", down='op.drop_column("users", "nick")')}),
    (RAILS, {"db/migrate/20240201000000_x.rb": rails("remove_column :users, :nick", method="down")}),
    (LARAVEL, {"database/migrations/2021_01_01_000000_x.php": laravel("", down=on_activities("$table->dropColumn('extra');"))}),
], ids=["alembic", "rails", "laravel"])
def test_the_rollback_side_of_a_migration_is_not_a_drop(tmp_path, old, new):
    assert drops(tmp_path, old, new) == ([], [])


def test_a_column_added_back_in_the_same_change_is_not_dropped(tmp_path):
    new = {"db/migrate/20240201000000_x.rb": rails("remove_column :users, :nick, :string"),
           "db/migrate/20240202000000_y.rb": rails("add_column :users, :nick, :text")}
    assert drops(tmp_path, RAILS, new) == ([], [])


def test_columns_of_a_table_that_comes_or_goes_in_the_change_are_left_out(tmp_path):
    new = {"db/migrate/20240201000000_x.rb": rails("create_table :teams do |t|\n      t.string :tag\n    end"),
           "db/migrate/20240202000000_y.rb": rails("remove_column :teams, :tag, :string"),
           "db/migrate/20240203000000_z.rb": rails("remove_column :users, :nick, :string"),
           "db/migrate/20240204000000_z.rb": rails("drop_table :users")}
    assert drops(tmp_path, RAILS, new) == ([], [])


def test_a_drop_is_reported_on_the_tables_new_name(tmp_path):
    new = {"db/migrate/20240201000000_x.rb": rails("remove_column :users, :nick, :string"),
           "db/migrate/20240202000000_y.rb": rails("rename_table :users, :people")}
    assert drops(tmp_path, RAILS, new) == ([("people", "nick", None)], [])


def test_the_file_and_line_of_the_drop(tmp_path):
    new = "db/migrate/20240201000000_x.rb"
    write(tmp_path, {**RAILS, new: rails("remove_column :users, :nick, :string")})
    found, _ = dropped_columns(tmp_path, [FileChange(new, None, "added")], {"tables": []})
    assert found == [DroppedColumn("users", "nick", None, new, 3)]


def test_an_edited_migration_is_named_as_not_read(tmp_path):
    name = "db/migrate/20240201000000_x.rb"
    found, limits = drops(tmp_path, RAILS, {name: rails("remove_column :users, :nick, :string")}, status="modified")
    assert found == [] and len(limits) == 1 and name in limits[0]


def test_a_migration_that_cannot_be_read_is_named(tmp_path):
    write(tmp_path, RAILS)
    name = "db/migrate/20240201000000_gone.rb"
    found, limits = dropped_columns(tmp_path, [FileChange(name, None, "added")], {"tables": []})
    assert found == [] and len(limits) == 1 and name in limits[0]


def test_files_outside_migration_folders_are_ignored(tmp_path):
    assert drops(tmp_path, RAILS, {"lib/x.rb": rails("remove_column :users, :nick, :string")}) == ([], [])


def test_fields_before_skips_unreadable_sibling_migration(tmp_path, monkeypatch):
    from pathlib import Path
    from aletheore.column_use.dropped import _fields_before

    mig_dir = tmp_path / "api" / "migrations"
    mig_dir.mkdir(parents=True)
    bad = mig_dir / "0001_bad.py"
    bad.write_text(DJANGO["api/migrations/0001_initial.py"])
    good = mig_dir / "0002_good.py"
    good.write_text(DJANGO["api/migrations/0001_initial.py"])
    orig_read_bytes = Path.read_bytes

    def fake_read_bytes(self):
        if self == bad:
            raise OSError("permission denied")
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", fake_read_bytes)
    tables = _fields_before(tmp_path, "api/migrations/0003_new.py", {"api/migrations/0003_new.py"})
    assert "api_check" in tables
