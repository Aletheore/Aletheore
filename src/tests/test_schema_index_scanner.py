from pathlib import Path

import pytest

from aletheore.static_analysis.schema_index_scanner import check_schema_indexes


def test_reports_unindexed_where_column_but_respects_declared_index(tmp_path):
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "001_schema.sql").write_text(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT, status TEXT);\n"
        "CREATE INDEX users_email_idx ON users (email);\n"
    )
    (tmp_path / "repository.py").write_text(
        'cursor.execute("SELECT id FROM users WHERE status = ?")\n'
        'cursor.execute("SELECT id FROM users WHERE email = ?")\n'
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert len(findings) == 1
    assert findings[0]["rule_id"] == "missing-index-for-sql-filter"
    assert findings[0]["path"] == "repository.py"
    assert "users.status" in findings[0]["message"]


def test_schema_index_scanner_reads_sql_file_beyond_previous_two_megabyte_cap(tmp_path):
    schema = tmp_path / "schema.sql"
    schema.write_text(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, state TEXT);\n"
        + "-- large schema padding\n" * 100_000
        + "SELECT id FROM users WHERE state = 'active';\n",
        encoding="utf-8",
    )
    assert schema.stat().st_size > 2 * 1024 * 1024

    findings = check_schema_indexes(tmp_path)["findings"]

    assert len(findings) == 1
    assert "users.state" in findings[0]["message"]


def test_schema_index_scanner_parses_orm_model_beyond_previous_two_megabyte_cap(tmp_path):
    model = tmp_path / "models.py"
    model.write_text(
        "# large ORM model padding\n" * 100_000
        + "from sqlalchemy import Column, String\n"
        + "class Account(Base):\n"
        + "    __tablename__ = 'accounts'\n"
        + "    email = Column(String)\n"
        + "session.query(Account).filter_by(email='x')\n",
        encoding="utf-8",
    )
    assert model.stat().st_size > 2 * 1024 * 1024

    findings = check_schema_indexes(tmp_path)["findings"]

    assert len(findings) == 1
    assert "accounts.email" in findings[0]["message"]


def test_resolves_aliases_and_composite_index_leftmost_column(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE orders (id INTEGER PRIMARY KEY, account_id INTEGER, state TEXT);\n"
        "CREATE INDEX orders_account_state ON orders (account_id, state);\n"
    )
    (tmp_path / "query.sql").write_text(
        "SELECT id FROM orders AS o WHERE o.account_id = 4;\n"
        "SELECT id FROM orders o WHERE o.state = 'open';\n"
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert len(findings) == 1
    assert "orders.state" in findings[0]["message"]
    assert findings[0]["line"] == 2


def test_nested_foreign_key_parentheses_do_not_hide_composite_primary_key(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE installations (installation_id BIGINT PRIMARY KEY);\n"
        "CREATE TABLE repo_public_status ("
        "installation_id BIGINT REFERENCES installations(installation_id), "
        "repo_full_name TEXT, enabled BOOLEAN, "
        "PRIMARY KEY (installation_id, repo_full_name));\n"
    )
    (tmp_path / "query.py").write_text(
        'db.execute("SELECT enabled FROM repo_public_status WHERE installation_id = 4 AND repo_full_name = \'x\'")\n'
    )

    assert check_schema_indexes(tmp_path)["findings"] == []


def test_composite_index_covers_ordered_column_after_equality_prefix(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE repo_history (installation_id INT, repo_full_name TEXT, scanned_at TEXT);\n"
        "CREATE INDEX repo_history_lookup ON repo_history (installation_id, repo_full_name, scanned_at DESC);\n"
    )
    (tmp_path / "query.py").write_text(
        'db.execute("SELECT * FROM repo_history WHERE installation_id = 3 AND repo_full_name = \'x\' ORDER BY scanned_at DESC")\n'
    )

    assert check_schema_indexes(tmp_path)["findings"] == []


def test_group_by_uses_matching_composite_index_prefix(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE events (tenant_id BIGINT, state TEXT, region TEXT);\n"
        "CREATE INDEX events_tenant_state ON events (tenant_id, state);\n"
    )
    (tmp_path / "query.sql").write_text(
        "SELECT tenant_id, state FROM events GROUP BY tenant_id, state;\n"
        "SELECT state FROM events GROUP BY state;\n"
        "SELECT state FROM events WHERE tenant_id = 7 GROUP BY state;\n"
        "SELECT state FROM events WHERE tenant_id = 7 OR region = 5 GROUP BY state;\n"
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert [(finding["line"], "events.state" in finding["message"])
            for finding in findings] == [(2, True), (4, False), (4, True)]


def test_resolves_schema_qualified_and_quoted_table_and_index_names(tmp_path):
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "001_schema.sql").write_text(
        'CREATE TABLE "app"."users" (id INTEGER PRIMARY KEY, email TEXT, state TEXT);\n'
        'CREATE INDEX "app"."users_email_idx" ON "app"."users" (email);\n'
    )
    (tmp_path / "query.sql").write_text(
        'SELECT id FROM "app"."users" AS u WHERE u.email = \'a@example.test\';\n'
        'SELECT id FROM app.users u WHERE u.state = \'active\';\n'
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert len(findings) == 1
    assert findings[0]["line"] == 2
    assert "users.state" in findings[0]["message"]


def test_checks_joined_table_predicates_against_their_own_indexes(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE customers (id INTEGER PRIMARY KEY, active BOOLEAN);\n"
        "CREATE TABLE invoices (id INTEGER PRIMARY KEY, customer_id INTEGER, state TEXT);\n"
        "CREATE INDEX invoices_customer_idx ON invoices (customer_id);\n"
    )
    (tmp_path / "query.sql").write_text(
        "SELECT c.id FROM customers c JOIN invoices i ON i.customer_id = c.id "
        "WHERE c.active = TRUE AND i.state = 'open';\n"
        "SELECT c.id FROM customers c JOIN invoices i ON i.customer_id = c.id "
        "WHERE unknown.state = 'open';\n"
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert len(findings) == 2
    assert {finding["message"].split(" on ", 1)[1].split(",", 1)[0] for finding in findings} == {
        "customers.active", "invoices.state",
    }


def test_ignores_unknown_qualified_table_aliases(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, state TEXT);\n"
    )
    (tmp_path / "query.sql").write_text(
        "SELECT u.id FROM users u WHERE unrelated.state = 'active';\n"
    )

    assert check_schema_indexes(tmp_path)["findings"] == []


def test_understands_postgres_and_sql_server_index_ddl_forms(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE UNLOGGED TABLE accounting.entries (id BIGINT, tenant_id BIGINT, state TEXT);\n"
        "CREATE INDEX entries_tenant_state ON accounting.entries USING btree (tenant_id, state);\n"
        "CREATE TABLE [sales].[orders] (id INT, state NVARCHAR(20));\n"
        "CREATE NONCLUSTERED INDEX IX_orders_state ON [sales].[orders] (state);\n"
    )
    (tmp_path / "query.sql").write_text(
        "SELECT id FROM accounting.entries e WHERE e.tenant_id = 7 AND e.state = 'open';\n"
        "SELECT id FROM [sales].[orders] o WHERE o.state = 'open';\n"
    )

    assert check_schema_indexes(tmp_path)["findings"] == []


def test_understands_postgres_concurrent_and_partitioned_index_ddl(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE accounting.events (id BIGINT, tenant_id BIGINT, state TEXT);\n"
        "CREATE INDEX CONCURRENTLY events_tenant_state "
        "ON ONLY accounting.events USING btree (tenant_id, state);\n"
        "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS events_id_unique "
        "ON ONLY accounting.events (id);\n"
        "CREATE INDEX CONCURRENTLY ON ONLY accounting.events (state);\n"
    )
    (tmp_path / "query.sql").write_text(
        "SELECT id FROM accounting.events WHERE tenant_id = 7 AND state = 'open';\n"
        "SELECT id FROM accounting.events WHERE id = 7;\n"
    )

    assert check_schema_indexes(tmp_path)["findings"] == []


def test_understands_sqlite_create_index_ddl(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE audit_log (id INTEGER PRIMARY KEY, tenant_id INTEGER, action TEXT);\n"
        "CREATE INDEX audit_log_tenant_action ON audit_log (tenant_id, action);\n"
    )
    (tmp_path / "query.sql").write_text(
        "SELECT id FROM audit_log WHERE tenant_id = 7 AND action = 'read';\n"
    )

    assert check_schema_indexes(tmp_path)["findings"] == []


def test_detects_postgres_ilike_and_standard_range_predicates(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE users (id BIGINT, email TEXT, age INTEGER, display_name TEXT, status TEXT);\n"
        "CREATE INDEX users_status_idx ON users (status);\n"
    )
    (tmp_path / "query.sql").write_text(
        "SELECT id FROM users WHERE email ILIKE '%@example.test';\n"
        "SELECT id FROM users WHERE age BETWEEN 18 AND 35;\n"
        "SELECT id FROM users WHERE display_name SIMILAR TO '(A|B)%';\n"
        "SELECT id FROM users WHERE status ILIKE 'active%';\n"
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert {(finding["line"], finding["message"].split(" on ", 1)[1].split(",", 1)[0])
            for finding in findings} == {
        (1, "users.email"),
        (2, "users.age"),
        (3, "users.display_name"),
    }


def test_qualified_identifier_regex_rejects_long_ambiguous_suffix_without_backtracking():
    import re

    from aletheore.static_analysis.schema_index_scanner import _QUALIFIED_IDENT

    identifier = ("__A." * 10_000) + "!"

    assert re.fullmatch(_QUALIFIED_IDENT, identifier) is None


def test_matches_functional_index_only_for_the_same_filter_expression(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE users (id BIGINT, email TEXT);\n"
        "CREATE INDEX users_lower_email_idx ON users (lower(email));\n"
    )
    (tmp_path / "query.sql").write_text(
        "SELECT id FROM users WHERE lower(email) = 'a@example.test';\n"
        "SELECT id FROM users WHERE email = 'a@example.test';\n"
        "SELECT id FROM users WHERE upper(email) = 'A@EXAMPLE.TEST';\n"
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert [finding["line"] for finding in findings] == [2, 3]
    assert all("users.email" in finding["message"] for finding in findings)


@pytest.mark.parametrize(
    "index_ddl",
    [
        "CREATE INDEX users_active_email ON users (email) WHERE deleted_at IS NULL;",
        "CREATE NONCLUSTERED INDEX users_active_email ON users (email) WHERE deleted_at IS NULL;",
    ],
    ids=["postgresql-sqlite-partial", "sqlserver-filtered"],
)
def test_partial_index_only_covers_queries_with_its_predicate(tmp_path, index_ddl):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE users (id INTEGER, email TEXT, deleted_at TIMESTAMP);\n"
        + index_ddl
    )
    (tmp_path / "query.sql").write_text(
        "SELECT id FROM users WHERE email = 'a@example.test';\n"
        "SELECT id FROM users AS u WHERE u.email = 'a@example.test' "
        "AND (u.deleted_at IS NULL);\n"
        "SELECT id FROM users WHERE email = 'a@example.test' "
        "AND (deleted_at IS NULL OR 1 = 1);\n"
        "SELECT u.id FROM users u JOIN users v ON v.id = u.id "
        "WHERE u.email = 'a@example.test' AND v.deleted_at IS NULL;\n"
    )

    findings = check_schema_indexes(tmp_path)["findings"]
    email_findings = [finding for finding in findings if "users.email" in finding["message"]]

    assert [finding["line"] for finding in email_findings] == [1, 3, 4]


def test_understands_mysql_inline_keys_and_composite_leftmost_prefix(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE sessions (id BIGINT PRIMARY KEY, tenant_id BIGINT, state VARCHAR(20), "
        "KEY ix_tenant_state (tenant_id, state), UNIQUE KEY uq_state (state));\n"
    )
    (tmp_path / "query.sql").write_text(
        "SELECT id FROM sessions WHERE tenant_id = 7 AND state = 'open';\n"
        "SELECT id FROM sessions WHERE state = 'expired' ORDER BY tenant_id;\n"
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    # The tenant-leading composite key covers the first query. The unique
    # state key also covers the second query's filter, while tenant_id is
    # available from the leftmost prefix for its ordering.
    assert findings == []


@pytest.mark.parametrize(
    ("schema", "query"),
    [
        (
            "CREATE UNLOGGED TABLE accounting.entries (id BIGINT, tenant_id BIGINT, state TEXT);\n"
            "CREATE INDEX entries_tenant ON accounting.entries USING btree (tenant_id);\n",
            "SELECT id FROM accounting.entries WHERE state = 'open';\n",
        ),
        (
            "CREATE TABLE [sales].[orders] (id INT, state NVARCHAR(20), status NVARCHAR(20));\n"
            "CREATE NONCLUSTERED INDEX IX_orders_state ON [sales].[orders] (state);\n",
            "SELECT id FROM [sales].[orders] WHERE status = 'open';\n",
        ),
        (
            "CREATE TABLE audit_log (id INTEGER PRIMARY KEY, tenant_id INTEGER, action TEXT);\n"
            "CREATE INDEX audit_log_tenant ON audit_log (tenant_id);\n",
            "SELECT id FROM audit_log WHERE action = 'read';\n",
        ),
        (
            "CREATE TABLE `sessions` (id BIGINT PRIMARY KEY, tenant_id BIGINT, state VARCHAR(20), "
            "KEY `ix_sessions_tenant` (`tenant_id`)) ENGINE=InnoDB;\n",
            "SELECT id FROM `sessions` WHERE state = 'expired';\n",
        ),
    ],
    ids=["postgresql", "sql-server", "sqlite", "mariadb-mysql-compatible"],
)
def test_reports_missing_filter_index_across_sql_dialects(tmp_path, schema, query):
    (tmp_path / "schema.sql").write_text(schema)
    (tmp_path / "query.sql").write_text(query)

    findings = check_schema_indexes(tmp_path)["findings"]

    assert len(findings) == 1


def test_reports_mysql_inline_key_missing_filter_column(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE sessions (id BIGINT PRIMARY KEY, tenant_id BIGINT, state VARCHAR(20), "
        "KEY ix_tenant_state (tenant_id, state));\n"
    )
    (tmp_path / "query.sql").write_text(
        "SELECT id FROM sessions WHERE state = 'expired';\n"
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert len(findings) == 1
    assert "sessions.state" in findings[0]["message"]


@pytest.mark.parametrize(
    ("schema", "query"),
    [
        (
            "CREATE TABLE sessions (id BIGINT, state VARCHAR(20));\n"
            "ALTER TABLE sessions ADD KEY ix_sessions_state (state);\n",
            "SELECT id FROM sessions WHERE state = 'open';\n",
        ),
        (
            "CREATE TABLE public.users (id BIGINT, email TEXT);\n"
            "ALTER TABLE public.users ADD CONSTRAINT uq_users_email UNIQUE (email);\n",
            "SELECT id FROM public.users WHERE email = 'person@example.test';\n",
        ),
        (
            "CREATE TABLE [sales].[orders] (id INT, state NVARCHAR(20));\n"
            "ALTER TABLE [sales].[orders] ADD CONSTRAINT PK_orders PRIMARY KEY CLUSTERED (id);\n",
            "SELECT state FROM [sales].[orders] WHERE id = 7;\n",
        ),
    ],
    ids=["mysql-add-key", "postgres-unique-constraint", "sqlserver-primary-key"],
)
def test_understands_indexes_added_with_alter_table(tmp_path, schema, query):
    (tmp_path / "schema.sql").write_text(schema)
    (tmp_path / "query.sql").write_text(query)

    assert check_schema_indexes(tmp_path)["findings"] == []


@pytest.mark.parametrize(
    "declaration",
    ["email TEXT UNIQUE", "email DECIMAL(10, 2) UNIQUE", "CONSTRAINT uq_users_email UNIQUE (email)"],
)
def test_unique_constraints_count_as_indexes(tmp_path, declaration):
    (tmp_path / "schema.sql").write_text(
        f"CREATE TABLE users (id BIGINT PRIMARY KEY, {declaration});\n"
    )
    (tmp_path / "query.sql").write_text(
        "SELECT id FROM users WHERE email = 'person@example.test';\n"
    )

    assert check_schema_indexes(tmp_path)["findings"] == []


@pytest.mark.parametrize(
    "extension",
    [".c", ".cpp", ".cs", ".go", ".java", ".js", ".kt", ".php", ".py", ".rb", ".rs", ".swift", ".ts"],
)
def test_embedded_sql_missing_index_coverage_across_supported_languages(tmp_path, extension):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE invoices (id BIGINT PRIMARY KEY, state VARCHAR(20));\n"
    )
    (tmp_path / f"query{extension}").write_text(
        'const query = "SELECT id FROM invoices WHERE state = \'open\'";\n'
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert len(findings) == 1
    assert findings[0]["path"] == f"query{extension}"
    assert "invoices.state" in findings[0]["message"]


def test_reads_common_sql_migration_and_script_suffixes(tmp_path):
    (tmp_path / "schema.ddl").write_text(
        "CREATE TABLE catalogue_items (id INTEGER PRIMARY KEY, category TEXT);\n"
    )
    (tmp_path / "query.psql").write_text(
        "SELECT id FROM catalogue_items WHERE category = 'books';\n"
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert len(findings) == 1
    assert findings[0]["path"] == "query.psql"
    assert "catalogue_items.category" in findings[0]["message"]


def test_ignores_sql_comments_without_masking_comment_markers_inside_literals(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "-- CREATE TABLE users (id INTEGER PRIMARY KEY, state TEXT);\n"
        "CREATE TABLE users (id INTEGER PRIMARY KEY, state TEXT);\n"
    )
    (tmp_path / "query.sql").write_text(
        "/* SELECT id FROM users WHERE commented = 1; */\n"
        "SELECT id FROM users WHERE state = 'value--still-literal';\n"
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert len(findings) == 1
    assert findings[0]["line"] == 2
    assert "users.state" in findings[0]["message"]


def test_comment_only_schema_does_not_create_fake_table_catalog(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "/* CREATE TABLE users (id INTEGER PRIMARY KEY, state TEXT); */\n"
    )
    (tmp_path / "query.sql").write_text(
        "SELECT id FROM users WHERE state = 'active';\n"
    )

    assert check_schema_indexes(tmp_path)["findings"] == []


def test_checks_explicit_sqlalchemy_model_indexes_and_filter_calls(tmp_path):
    (tmp_path / "models.py").write_text(
        "from sqlalchemy import Column, Index\n"
        "class Account(Base):\n"
        "    __tablename__ = 'accounts'\n"
        "    id = Column(Integer, primary_key=True)\n"
        "    tenant_id = Column(Integer, index=True)\n"
        "    state = Column(String)\n"
        "    description = Column(String)\n"
        "    __table_args__ = (Index('ix_account_tenant_state', 'tenant_id', 'state'),)\n"
        "\n"
        "session.query(Account).filter_by(tenant_id=7, state='open')\n"
        "session.query(Account).filter(Account.description == value)\n"
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert len(findings) == 1
    assert "accounts.description" in findings[0]["message"]
    assert findings[0]["line"] == 11


def test_checks_django_model_meta_table_and_declared_index(tmp_path):
    (tmp_path / "models.py").write_text(
        "class Event(models.Model):\n"
        "    tenant_id = models.IntegerField()\n"
        "    state = models.CharField(max_length=20)\n"
        "    created_at = models.DateTimeField()\n"
        "    class Meta:\n"
        "        db_table = 'events'\n"
        "        indexes = [models.Index(fields=['tenant_id', 'created_at'])]\n"
        "\n"
        "Event.objects.filter(tenant_id=7, state='open')\n"
        "Event.objects.filter(tenant_id=7).order_by('created_at')\n"
    )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert len(findings) == 1
    assert "events.state" in findings[0]["message"]
    assert findings[0]["line"] == 9


def test_django_lookup_field_regex_handles_nested_lookup_and_long_underscores():
    from aletheore.static_analysis.schema_index_scanner import _DJANGO_FIELDS

    lookup_fields = _DJANGO_FIELDS.findall("tenant_id__icontains='x'")
    assert [field.split("__", 1)[0] for field in lookup_fields] == ["tenant_id"]
    assert _DJANGO_FIELDS.findall("field=" + ("_" * 20_000)) == ["field"]
    repeated_lookup = _DJANGO_FIELDS.findall("field" + "__A" * 5_000 + "='x'")
    assert [field.split("__", 1)[0] for field in repeated_lookup] == ["field"]


def test_orm_check_requires_an_explicit_table_name(tmp_path):
    (tmp_path / "models.py").write_text(
        "class Account(Base):\n"
        "    email = Column(String)\n"
        "session.query(Account).filter_by(email='x')\n"
    )

    assert check_schema_indexes(tmp_path)["findings"] == []


def test_orm_check_skips_ambiguous_model_class_names(tmp_path):
    (tmp_path / "accounts.py").write_text(
        "class User(Base):\n"
        "    __tablename__ = 'accounts'\n"
        "    email = Column(String)\n"
    )
    (tmp_path / "identities.py").write_text(
        "class User(Base):\n"
        "    __tablename__ = 'identities'\n"
        "    email = Column(String)\n"
        "User.query.filter_by(email='x')\n"
    )

    result = check_schema_indexes(tmp_path)

    assert result["findings"] == []
    assert "ambiguous ORM model name" in " ".join(result["tools_skipped"])


def test_does_not_guess_without_local_schema_or_index_known_table(tmp_path):
    (tmp_path / "query.py").write_text('db.execute("SELECT * FROM external_table WHERE key = 1")')
    assert check_schema_indexes(tmp_path)["findings"] == []


def test_ignores_symlinked_schema_file(tmp_path):
    outside = tmp_path.parent / "outside-schema.sql"
    outside.write_text("CREATE TABLE users (id INT, state TEXT);\n")
    (tmp_path / "schema.sql").symlink_to(outside)
    (tmp_path / "query.sql").write_text("SELECT id FROM users WHERE state = 'x';\n")

    assert check_schema_indexes(tmp_path)["findings"] == []


def test_finds_embedded_sql_in_every_supported_source_language(tmp_path):
    (tmp_path / "schema.sql").write_text(
        "CREATE TABLE events (id INTEGER PRIMARY KEY, tenant_id INTEGER, created_at TEXT);\n"
        "CREATE INDEX events_tenant_idx ON events (tenant_id);\n"
    )
    suffixes = ["py", "js", "ts", "go", "rs", "java", "kt", "rb", "php", "c", "cpp", "cs", "swift"]
    for suffix in suffixes:
        (tmp_path / f"query.{suffix}").write_text(
            'run("SELECT id FROM events WHERE tenant_id = 7 ORDER BY created_at")\n'
        )

    findings = check_schema_indexes(tmp_path)["findings"]

    assert {Path(finding["path"]).suffix[1:] for finding in findings} == set(suffixes)
    assert all("events.created_at" in finding["message"] for finding in findings)
