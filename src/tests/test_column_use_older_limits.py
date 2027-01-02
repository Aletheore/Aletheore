"""Migrations that used to be read wrongly or not at all, and SQL subqueries."""

import pytest

from aletheore.scanner.detect import _detect_migration_directories
from aletheore.schema_map import extract_schema, sql_events_from_text
from tests.test_column_use_dropped import alembic, drops, rails, write
from tests.test_column_use_link import LARAVEL, QUERY, RAILS, links

MYSQL = {"config/database.yml": "default:\n  adapter: mysql2\n"}
SQLITE = {"config/database.yml": "default:\n  adapter: sqlite3\n"}
USERS = {"migrations/001.sql": "CREATE TABLE users (id int, nick text, email text);\n"}


def tables(repo, files):
    write(repo, files)
    schema = extract_schema(repo, [d["path"] for d in _detect_migration_directories(repo)])
    return {t["name"]: [c["name"] for c in t["columns"]] for t in schema["tables"]}


# ---- dropping a column without the word COLUMN, in the project's own SQL

@pytest.mark.parametrize("name", ["nick", '"nick"', "`nick`", "[nick]"])
def test_sqlite_drops_a_column_without_the_word_column(name):
    events, unsupported = sql_events_from_text(f"ALTER TABLE users DROP {name};", "a.sql", dialect="sqlite")
    assert ([(e["kind"], e["table"], e["name"]) for e in events], unsupported) == ([("remove_column", "users", "nick")], [])


@pytest.mark.parametrize("what", ["CHECK positive", "CONSTRAINT positive", "PRIMARY KEY"])
def test_sqlite_other_drops_are_not_columns(what):
    events, _ = sql_events_from_text(f"ALTER TABLE users DROP {what};", "a.sql", dialect="sqlite")
    assert "remove_column" not in {e["kind"] for e in events}


@pytest.mark.parametrize(("config", "statement", "expected"), [
    (MYSQL, "ALTER TABLE `users` DROP `nick`;", ("users", "nick", None)),
    (MYSQL, "ALTER TABLE `users` CHANGE `nick` `label` text;", ("users", "nick", "label")),
    (SQLITE, "ALTER TABLE users DROP nick;", ("users", "nick", None)),
])
def test_a_drop_is_read_in_the_projects_own_sql(tmp_path, config, statement, expected):
    assert drops(tmp_path, {**config, **USERS}, {"migrations/002.sql": statement}) == ([expected], [])


def test_a_drop_in_a_folder_named_after_its_database(tmp_path):
    old = {"migrations/mysql/001.sql": USERS["migrations/001.sql"]}
    assert drops(tmp_path, old, {"migrations/mysql/002.sql": "ALTER TABLE `users` DROP `nick`;"}) == ([("users", "nick", None)], [])


def test_sql_inside_a_migration_is_read_in_the_projects_own_sql(tmp_path):
    old = {**MYSQL, "db/migrate/20240101000000_a.rb": rails("create_table :users do |t|\n      t.string :nick\n    end")}
    new = {"db/migrate/20240201000000_b.rb": rails('execute "ALTER TABLE `users` DROP `nick`"')}
    assert drops(tmp_path, old, new) == ([("users", "nick", None)], [])


# ---- Rails migrations below the root

CREATE = rails("create_table :users do |t|\n      t.string :nick\n    end")


@pytest.mark.parametrize("folder", ["backend", "apps/web"])
def test_a_rails_app_in_a_subfolder(tmp_path, folder):
    assert tables(tmp_path, {f"{folder}/db/migrate/20240101000000_a.rb": CREATE}) == {"users": ["id", "nick"]}


def test_a_schema_file_in_a_subfolder(tmp_path):
    schema = 'ActiveRecord::Schema[7.0].define(version: 2024_02_01_000000) do\n  create_table "users" do |t|\n    t.string "email"\n  end\nend\n'
    assert tables(tmp_path, {"backend/db/schema.rb": schema, "backend/db/migrate/20240101000000_a.rb": CREATE}) == {"users": ["id", "email"]}


def test_a_drop_in_a_subfolder(tmp_path):
    new = {"backend/db/migrate/20240201000000_b.rb": rails("remove_column :users, :nick")}
    assert drops(tmp_path, {"backend/db/migrate/20240101000000_a.rb": CREATE}, new) == ([("users", "nick", None)], [])


@pytest.mark.parametrize("folder", ["spec/dummy", "test/dummy", "engines/blog/spec/internal", "vendor/bundle/x"])
def test_the_app_a_test_suite_uses_is_not_the_database(tmp_path, folder):
    assert tables(tmp_path, {f"{folder}/db/migrate/20240101000000_a.rb": CREATE}) == {}


def test_a_folder_without_migrations_is_not_one(tmp_path):
    write(tmp_path, {"internal/db/migrate/migrate.go": "package migrate\n"})
    assert _detect_migration_directories(tmp_path) == []


def test_the_root_folder_is_listed_once(tmp_path):
    write(tmp_path, {"db/migrate/20240101000000_a.rb": CREATE})
    assert _detect_migration_directories(tmp_path) == [{"path": "db/migrate", "file_count": 1}]


# ---- Alembic files, in the order they run

def table(name="users", column="nick"):
    return f'op.create_table("{name}", sa.Column("{column}", sa.String()))'


def rename(old, new):
    return f'op.alter_column("users", "{old}", new_column_name="{new}")'


V = "migrations/versions"


def test_alembic_files_run_in_revision_order(tmp_path):
    assert tables(tmp_path, {
        f"{V}/f_first.py": alembic(table(), revision="1", before=""),
        f"{V}/c_second.py": alembic(rename("nick", "label"), revision="2", before="1"),
        f"{V}/a_third.py": alembic(rename("label", "title"), revision="3", before="2")}) == {"users": ["title"]}


@pytest.mark.parametrize("header", [
    'revision: str = "2"\ndown_revision: Union[str, None] = "1"',
    "revision = '2'\ndown_revision = ('1',)",
    'revision = "2"\ndown_revision = (\n    "0",  # "9"\n    "1",\n)',
    'revision = "2"\ndown_revision = None\ndepends_on = "1"',
])
def test_the_ways_a_revision_names_the_one_before(tmp_path, header):
    second = alembic(rename("nick", "label"), revision="2", before="1").replace('revision = "2"\ndown_revision = "1"', header)
    assert header in second
    files = {f"{V}/b.py": alembic(table(), revision="1", before="0"), f"{V}/z.py": alembic(table("other"), revision="0", before=""), f"{V}/a.py": second}
    assert tables(tmp_path, files)["users"] == ["label"]


def test_a_loop_or_a_missing_revision_does_not_stop_the_read(tmp_path):
    assert tables(tmp_path, {
        f"{V}/a.py": alembic(table("a"), revision="1", before="2"), f"{V}/b.py": alembic(table("b"), revision="2", before="1"),
        f"{V}/c.py": alembic(table("c"), revision="3", before="gone")}) == {"a": ["nick"], "b": ["nick"], "c": ["nick"]}


def test_a_long_chain_in_reverse(tmp_path):
    files = {f"{V}/{3000 - n:05}.py": alembic("pass", revision=f"r{n}", before=f"r{n - 1}") for n in range(1, 3000)}
    files[f"{V}/99999.py"] = alembic(table(), revision="r0", before="")
    files[f"{V}/00000.py"] = alembic(rename("nick", "label"), revision="last", before="r2999")
    assert tables(tmp_path, files) == {"users": ["label"]}


def test_revisions_spread_over_two_folders(tmp_path):
    assert tables(tmp_path, {
        "a/versions/x.py": alembic(rename("nick", "label"), revision="2", before="1"),
        "b/versions/x.py": alembic(table(), revision="1", before="")}) == {"users": ["label"]}


def test_drops_are_followed_in_revision_order(tmp_path):
    old = {f"{V}/z.py": alembic(table(), revision="1", before="")}
    new = {f"{V}/b.py": alembic('op.rename_table("users", "people")', revision="2", before="1"),
           f"{V}/a.py": alembic('op.drop_column("people", "nick")', revision="3", before="2")}
    assert drops(tmp_path, old, new) == ([("people", "nick", None)], [])
    new = {f"{V}/b.py": alembic('op.drop_column("users", "nick")', revision="2", before="1"),
           f"{V}/a.py": alembic('op.rename_table("users", "people")', revision="3", before="2")}
    assert drops(tmp_path / "other", old, new) == ([("people", "nick", None)], [])


# ---- SQL subqueries

@pytest.mark.parametrize(("code", "wanted", "expected"), [
    ("User.where('id IN (SELECT id FROM pages WHERE title = 1)')", "pages.title", [QUERY]),
    ("User.where('id IN (SELECT user_id FROM posts)')", "posts.user_id", [QUERY]),
    ("User.where('id IN (SELECT user_id FROM posts)')", "users.id", [QUERY]),
    ("Page.where('1 IN (SELECT id FROM posts WHERE title = 1)')", "pages.title", []),
    ("Page.where('1 IN (SELECT id FROM posts WHERE title = 1)')", "pages.id", []),
    ("Page.where('1 IN (SELECT id FROM posts WHERE title = 1)')", "posts.title", [QUERY]),
    ("Page.where('title = 1 AND id IN (SELECT user_id FROM posts)')", "pages.title", [QUERY]),
    ("Page.where('id IN (SELECT user_id FROM posts) AND title = 1')", "pages.title", [QUERY]),
    ("Page.where('1 > (SELECT count(*) FROM posts WHERE lower(title) = 1)')", "posts.title", [QUERY]),
    ("Page.where('1 > (SELECT count(*) FROM posts WHERE lower(title) = 1)')", "pages.title", []),
    ("User.where('EXISTS (SELECT 1 FROM posts WHERE nick = title)')", "users.nick", [QUERY]),  # posts has no nick
    ("Page.where('1 IN (SELECT 1 FROM archive WHERE title = 1)')", "pages.title", []),  # not a table we know
    ("Page.where('1 IN (SELECT 1 FROM posts, pages WHERE title = 1)')", "pages.title", []),  # either of the two
    ("Page.where('1 IN (SELECT 1 FROM posts p JOIN users u ON u.id = user_id WHERE nick = 1)')", "users.nick", [QUERY]),
    ("Page.where('1 IN (SELECT 1 FROM posts WHERE user_id IN (SELECT id FROM users WHERE nick = 1))')", "users.nick", [QUERY]),
    ("Page.where('1 IN (SELECT 1 FROM posts WHERE user_id IN (SELECT id FROM users WHERE nick = 1))')", "posts.user_id", [QUERY]),
    ("Page.where('id = (SELECT max(id) FROM pages)')", "pages.id", [QUERY]),
    ("Page.where('(title = 1 OR id = 2)')", "pages.title", [QUERY]),
])
def test_a_subquery_has_its_own_table(tmp_path, code, wanted, expected):
    assert links(tmp_path, RAILS, "lib/x.rb", code, wanted) == expected


def test_a_subquery_in_laravel(tmp_path):
    code = "<?php\nPost::whereRaw('user_id in (select id from users where nick = 1)')->get();"
    assert links(tmp_path, LARAVEL, "app/x.php", code, "users.nick") == [QUERY]
    assert links(tmp_path, LARAVEL, "app/x.php", code, "posts.id") == []


# ---- two Rails models of one name, one of them in a namespace

TWO = {"app/models/user.rb": "class User < ApplicationRecord\n  has_many :pages\n  has_many :blog_pages, class_name: 'Blog::Page'\nend\n",
       "app/models/page.rb": "class Page < ApplicationRecord\n  def f = title\nend\n",
       "app/models/account.rb": "class Account < ApplicationRecord\nend\n",
       "blog/app/models/blog/page.rb": "module Blog\n  class Page < ApplicationRecord\n    self.table_name = 'posts'\n    def f = title\n  end\nend\n",
       "blog/app/models/blog/account.rb": "module Blog\n  class Account < ApplicationRecord\n    has_many :pages\n  end\nend\n"}


@pytest.mark.parametrize(("code", "expected"), [
    ("Page.where(title: 1)", [QUERY]),
    ("::Page.where(title: 1)", [QUERY]),
    ("User.find(1).pages.each { |p| p.title }", [("relation", "used")]),
    ("module Shop\n  Page.where(title: 1)\nend", [QUERY]),
    ("Blog::Page.where(title: 1)", []),
    ("module Blog\n  Page.where(title: 1)\nend", []),
    ("module Blog::Api\n  Page.where(title: 1)\nend", []),
    ("module Blog\n  ::Page.where(title: 1)\nend", [QUERY]),
    ("User.find(1).blog_pages.each { |p| p.title }", []),
])
def test_a_model_in_a_namespace_does_not_hide_the_plain_one(tmp_path, code, expected):
    assert links(tmp_path, TWO, "lib/x.rb", code, "pages.title") == expected


def test_each_of_the_two_reads_only_its_own_column(tmp_path):
    from tests.test_column_use_link import uses
    assert [u.file for u in uses(tmp_path, TWO, "pages.title")] == ["app/models/page.rb"]


def test_two_plain_models_of_one_name_stay_out(tmp_path):
    files = {"a/page.rb": "class Page < ApplicationRecord\nend\n", "b/page.rb": "class Page < ApplicationRecord\n  self.table_name = 'posts'\nend\n"}
    assert links(tmp_path, files, "lib/x.rb", "Page.where(title: 1)", "pages.title") == []
