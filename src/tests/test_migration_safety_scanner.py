from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.migration_safety_scanner import check_migration_safety


def test_detects_destructive_migration_without_rollback_for_every_language(tmp_path):
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    extensions = {
        language: extension for extension, (language, _grammar) in LANGUAGE_BY_EXTENSION.items()
    }
    assert set(extensions) == supported
    (tmp_path / "db" / "migrations").mkdir(parents=True)
    for language, extension in extensions.items():
        (tmp_path / "db" / "migrations" / f"drop{extension}").write_text(
            'Migration.dropTable("records")\n'
        )

    result = check_migration_safety(tmp_path)

    assert len(result["findings"]) == len(supported)
    assert {finding["rule_id"] for finding in result["findings"]} == {
        "destructive-migration-without-down-step"
    }


def test_recognizes_explicit_rollback_and_framework_managed_reversal(tmp_path):
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "explicit.sql").write_text(
        "-- up\nDROP TABLE records;\n-- down\nCREATE TABLE records (id INT);\n"
    )
    (migrations / "django.py").write_text(
        "class Migration(migrations.Migration):\n"
        "    operations = [migrations.RemoveField(model_name='record', name='old')]\n"
    )
    (migrations / "rails.rb").write_text(
        "class RemoveOld < ActiveRecord::Migration\n"
        "  def change\n    remove_column :records, :old\n  end\nend\n"
    )

    assert check_migration_safety(tmp_path)["findings"] == []


def test_reports_inventory_caps_and_ignores_non_migration_paths(tmp_path, monkeypatch):
    from aletheore.static_analysis import migration_safety_scanner

    (tmp_path / "migrations").mkdir()
    (tmp_path / "migrations" / "drop.sql").write_text("DROP TABLE records;\n")
    (tmp_path / "app.py").write_text('db.dropTable("records")\n')
    monkeypatch.setattr(migration_safety_scanner, "_MAX_FILES", 0)

    result = check_migration_safety(tmp_path)

    assert result["findings"] == []
    assert any("inventory cap" in reason for reason in result["tools_skipped"])


def test_scans_sql_migration_larger_than_previous_one_megabyte_limit(tmp_path):
    migration = tmp_path / "db" / "migrations" / "0002_drop.sql"
    migration.parent.mkdir(parents=True)
    migration.write_text("-- " + ("large migration padding " * 50_000) + "\nDROP TABLE records;\n")
    assert migration.stat().st_size > 1_000_000

    result = check_migration_safety(tmp_path)

    assert [finding["rule_id"] for finding in result["findings"]] == [
        "destructive-migration-without-down-step"
    ]
    assert result["tools_skipped"] == []


def _django_project(tmp_path, model_source, migration_source):
    app = tmp_path / "accounts"
    (app / "migrations").mkdir(parents=True)
    (app / "models.py").write_text(model_source)
    (app / "migrations" / "0001_initial.py").write_text(migration_source)


def test_reports_django_model_field_missing_from_local_migrations(tmp_path):
    _django_project(
        tmp_path,
        "from django.db import models\nclass Account(models.Model):\n    name = models.CharField(max_length=80)\n    active = models.BooleanField(default=True)\n",
        "from django.db import migrations, models\nclass Migration(migrations.Migration):\n    operations = [migrations.CreateModel(name='Account', fields=[('id', models.AutoField(primary_key=True)), ('name', models.CharField(max_length=80))])]\n",
    )

    findings = check_migration_safety(tmp_path)["findings"]

    assert [(item["rule_id"], item["message"]) for item in findings] == [
        ("django-model-field-missing-from-migrations", "Django model field 'active' is absent from the replayed migration table 'accounts_account'.")
    ]


def test_scans_django_model_source_after_previous_one_megabyte_limit(tmp_path):
    padding = "# large Django model padding\n" * 50_000
    _django_project(
        tmp_path,
        padding + "from django.db import models\n"
        "class Account(models.Model):\n    active = models.BooleanField(default=True)\n",
        "from django.db import migrations, models\n"
        "class Migration(migrations.Migration):\n"
        "    operations = [migrations.CreateModel(name='Account', fields=[('id', models.AutoField(primary_key=True))])]\n",
    )
    assert (tmp_path / "accounts" / "models.py").stat().st_size > 1_000_000

    findings = check_migration_safety(tmp_path)["findings"]

    assert [finding["rule_id"] for finding in findings] == [
        "django-model-field-missing-from-migrations"
    ]


def test_scans_django_migration_operation_after_former_two_megabyte_limit(tmp_path):
    padding = "# migration padding\n" * 150_000
    migration = (
        padding
        + "from django.db import migrations, models\n"
        + "class Migration(migrations.Migration):\n"
        + "    operations = [migrations.DeleteModel(name='Account')]\n"
    )
    _django_project(
        tmp_path,
        "from django.db import models\nclass Account(models.Model):\n    active = models.BooleanField(default=True)\n",
        migration,
    )
    path = tmp_path / "accounts" / "migrations" / "0001_initial.py"
    assert path.stat().st_size > 2 * 1024 * 1024

    from aletheore.orm_migrations import extract_django_migrations

    events, sources = extract_django_migrations(tmp_path, ["accounts/migrations"])

    assert sources == ["accounts/migrations/0001_initial.py"]
    assert events


def test_django_model_fields_are_compared_per_class_and_match_migrations(tmp_path):
    _django_project(
        tmp_path,
        "from django.db import models\nclass Account(models.Model):\n    name = models.CharField(max_length=80)\nclass Invoice(models.Model):\n    amount = models.DecimalField(max_digits=8, decimal_places=2)\n",
        "from django.db import migrations, models\nclass Migration(migrations.Migration):\n    operations = [\n        migrations.CreateModel(name='Account', fields=[('id', models.AutoField(primary_key=True)), ('name', models.CharField(max_length=80))]),\n        migrations.CreateModel(name='Invoice', fields=[('id', models.AutoField(primary_key=True)), ('amount', models.DecimalField(max_digits=8, decimal_places=2))]),\n    ]\n",
    )

    assert check_migration_safety(tmp_path)["findings"] == []


def test_skips_ambiguous_django_model_layouts(tmp_path):
    _django_project(
        tmp_path,
        "from django.db import models\nclass Account(models.Model):\n    name = models.CharField(max_length=80)\n    class Meta:\n        db_table = 'legacy_accounts'\n",
        "from django.db import migrations, models\nclass Migration(migrations.Migration):\n    operations = [migrations.CreateModel(name='Account', fields=[('id', models.AutoField(primary_key=True))])]\n",
    )

    result = check_migration_safety(tmp_path)

    assert result["findings"] == []
    assert any("not compared" in reason for reason in result["tools_skipped"])


def _alembic_revision(path, revision, down_revision, operation):
    path.write_text(
        f"revision = {revision!r}\ndown_revision = {down_revision!r}\n"
        "from alembic import op\nimport sqlalchemy as sa\n"
        f"def upgrade():\n    {operation}\n"
        "def downgrade():\n    pass\n"
    )


def test_flags_incomparable_alembic_revisions_touching_the_same_table(tmp_path):
    versions = tmp_path / "alembic" / "versions"
    versions.mkdir(parents=True)
    _alembic_revision(versions / "base.py", "base", None, "op.create_table('users', sa.Column('id', sa.Integer()))")
    _alembic_revision(versions / "left.py", "left", "base", "op.add_column('users', sa.Column('left_value', sa.String()))")
    _alembic_revision(versions / "right.py", "right", "base", "op.add_column('users', sa.Column('right_value', sa.String()))")

    findings = check_migration_safety(tmp_path)["findings"]

    assert len(findings) == 1
    assert findings[0]["rule_id"] == "parallel-migrations-touch-same-table"
    assert "'users'" in findings[0]["message"]


def test_does_not_flag_sequential_alembic_revisions_touching_the_same_table(tmp_path):
    versions = tmp_path / "alembic" / "versions"
    versions.mkdir(parents=True)
    _alembic_revision(versions / "base.py", "base", None, "op.create_table('users', sa.Column('id', sa.Integer()))")
    _alembic_revision(versions / "next.py", "next", "base", "op.add_column('users', sa.Column('name', sa.String()))")

    assert check_migration_safety(tmp_path)["findings"] == []


def _django_migration(path, dependencies, operation):
    path.write_text(
        "from django.db import migrations, models\n"
        f"class Migration(migrations.Migration):\n    dependencies = {dependencies!r}\n"
        f"    operations = [{operation}]\n"
    )


def test_flags_parallel_django_migrations_touching_the_same_table(tmp_path):
    migrations = tmp_path / "accounts" / "migrations"
    migrations.mkdir(parents=True)
    _django_migration(
        migrations / "0001_base.py", [],
        "migrations.CreateModel(name='Account', fields=[('id', models.AutoField(primary_key=True))])",
    )
    _django_migration(
        migrations / "0002_left.py", [("accounts", "0001_base")],
        "migrations.AddField(model_name='account', name='left_value', field=models.CharField(max_length=10))",
    )
    _django_migration(
        migrations / "0002_right.py", [("accounts", "0001_base")],
        "migrations.AddField(model_name='account', name='right_value', field=models.CharField(max_length=10))",
    )

    findings = check_migration_safety(tmp_path)["findings"]

    assert len(findings) == 1
    assert findings[0]["rule_id"] == "parallel-migrations-touch-same-table"
    assert "accounts_account" in findings[0]["message"]


def test_does_not_flag_sequential_django_migrations_touching_the_same_table(tmp_path):
    migrations = tmp_path / "accounts" / "migrations"
    migrations.mkdir(parents=True)
    _django_migration(
        migrations / "0001_base.py", [],
        "migrations.CreateModel(name='Account', fields=[('id', models.AutoField(primary_key=True))])",
    )
    _django_migration(
        migrations / "0002_next.py", [("accounts", "0001_base")],
        "migrations.AddField(model_name='account', name='name', field=models.CharField(max_length=10))",
    )

    assert check_migration_safety(tmp_path)["findings"] == []
