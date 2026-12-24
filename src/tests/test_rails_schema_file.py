"""Rails apps squash old migrations away, so db/schema.rb is the only full
description of the database. These tests cover reading it."""

import pytest

from aletheore.schema_map import extract_schema
from tests.symlinks import symlink_or_skip

SCHEMA = '''\
# This file is auto-generated from the current state of the database.
ActiveRecord::Schema[8.1].define(version: 2026_01_02_000000) do
  create_enum "account_status", ["ok", "error"]

  create_table "categories", force: :cascade do |t|
    t.string "name", null: false
  end

  create_table "accounts", id: :uuid, default: -> { "gen_random_uuid()" }, force: :cascade do |t|
    t.bigint "category_id", null: false
    t.bigint "owner_id"
    t.virtual "label", type: :string, as: "upper(name)", stored: true
    t.enum "status", default: "ok", enum_type: "account_status"
    t.citext "email"
    t.index ["category_id", "status"], name: "idx_accounts_cat", unique: true
    t.index ["email"], name: "index_accounts_on_email"
    t.check_constraint "owner_id > 0", name: "owner_positive"
  end

  create_table "blobs", primary_key: "key", id: :string, force: :cascade do |t|
    t.binary "data"
  end

  create_table "memberships", primary_key: ["group_id", "user_id"], force: :cascade do |t|
    t.bigint "group_id", null: false
    t.bigint "user_id", null: false
  end

  create_table "links", id: false, force: :cascade do |t|
    t.bigint "a_id"
  end

  add_foreign_key "accounts", "categories"
  add_foreign_key "accounts", "blobs", column: "owner_id", primary_key: "key", on_delete: :cascade
end
'''


def _repo(tmp_path, schema=SCHEMA, migrations=None):
    (tmp_path / "db/migrate").mkdir(parents=True)
    if schema is not None:
        (tmp_path / "db/schema.rb").write_text(schema)
    for name, body in (migrations or {}).items():
        (tmp_path / "db/migrate" / name).write_text(
            f"class M < ActiveRecord::Migration[8.1]\n  def change\n    {body}\n  end\nend\n"
        )
    return tmp_path


def _tables(result):
    return {t["name"]: {c["name"]: c for c in t["columns"]} for t in result["tables"]}


def test_tables_squashed_out_of_the_migrations_are_found(tmp_path):
    repo = _repo(tmp_path, migrations={"20250101000000_a.rb": 'add_column :categories, :slug, :string'})
    result = extract_schema(repo, ["db/migrate"])
    assert set(_tables(result)) == {"categories", "accounts", "blobs", "memberships", "links"}
    assert result["dialect"] == ["rails"]
    assert result["sources"] == ["db/schema.rb"]
    assert result["unsupported"] == []
    assert result["tables"][0]["file"] == "db/schema.rb"


def test_every_column_type_in_the_file_is_a_column(tmp_path):
    accounts = _tables(extract_schema(_repo(tmp_path), ["db/migrate"]))["accounts"]
    assert list(accounts) == ["id", "category_id", "owner_id", "label", "status", "email"]
    assert (accounts["id"]["type"], accounts["id"]["primary_key"]) == ("UUID", True)
    assert accounts["label"]["type"] == "STRING"
    assert accounts["status"]["type"] == "ENUM"
    assert accounts["email"]["type"] == "CITEXT"


def test_primary_key_options(tmp_path):
    tables = _tables(extract_schema(_repo(tmp_path), ["db/migrate"]))
    assert {n: c["primary_key"] for n, c in tables["blobs"].items()} == {"key": True, "data": False}
    assert tables["blobs"]["key"]["type"] == "STRING"
    assert {n: c["primary_key"] for n, c in tables["memberships"].items()} == {"group_id": True, "user_id": True}
    assert list(tables["links"]) == ["a_id"]


def test_indexes_and_foreign_keys(tmp_path):
    result = extract_schema(_repo(tmp_path), ["db/migrate"])
    assert [(i["name"], i["columns"], i["unique"]) for i in result["indexes"]] == [
        ("idx_accounts_cat", ["category_id", "status"], True),
        ("index_accounts_on_email", ["email"], False),
    ]
    assert [(r["from_column"], r["to_table"], r["to_column"], r["on_delete"]) for r in result["relations"]] == [
        ("category_id", "categories", "id", None),
        ("owner_id", "blobs", "key", "CASCADE"),
    ]


def test_a_migration_newer_than_the_file_is_still_applied(tmp_path):
    repo = _repo(tmp_path, migrations={
        "20260102000000_old.rb": "remove_column :categories, :name",
        "20260103000000_new.rb": "add_column :categories, :slug, :string",
    })
    result = extract_schema(repo, ["db/migrate"])
    assert list(_tables(result)["categories"]) == ["id", "name", "slug"]
    assert result["sources"] == ["db/migrate/20260103000000_new.rb", "db/schema.rb"]


def test_an_unusable_schema_file_falls_back_to_the_migrations(tmp_path):
    repo = _repo(tmp_path, schema="# nothing here\n", migrations={
        "20250101000000_a.rb": "create_table :posts do |t|\n      t.string :title\n    end",
    })
    result = extract_schema(repo, ["db/migrate"])
    assert list(_tables(result)["posts"]) == ["id", "title"]
    assert result["sources"] == ["db/migrate/20250101000000_a.rb"]


def test_a_symlinked_schema_file_is_not_followed(tmp_path):
    repo = _repo(tmp_path / "repo", schema=None)
    (tmp_path / "outside.rb").write_text(SCHEMA)
    symlink_or_skip(repo / "db/schema.rb", tmp_path / "outside.rb")
    assert extract_schema(repo, ["db/migrate"])["tables"] == []


def test_uuid_ids_and_multi_column_indexes_in_plain_migrations(tmp_path):
    repo = _repo(tmp_path, schema=None, migrations={
        "20250101000000_a.rb": "create_table :posts, id: :uuid do |t|\n      t.string :title\n"
                               "      t.index [:title, :id], unique: true\n    end",
    })
    result = extract_schema(repo, ["db/migrate"])
    assert _tables(result)["posts"]["id"]["type"] == "UUID"
    assert [(i["name"], i["columns"]) for i in result["indexes"]] == [
        ("index_posts_on_title_and_id", ["title", "id"])
    ]


POSTS = '''  create_table "posts" do |t|
    t.string "title"
    t.string "email"
    t.bigint "person_id"
    t.bigint "shop_id"
    t.bigint "basket_id"
  end
'''
OLD = "20250101000000_a.rb"
CREATE_COMMENTS = "create_table :comments do |t|\n      t.string :body\n    end"


def _schema(body, define="ActiveRecord::Schema[8.1].define(version: 2026_01_02_000000) do"):
    return f"{define}\n{body}end\n"


def _relations(result):
    return [(r["from_table"], r["from_column"], r["to_table"], r["to_column"]) for r in result["relations"]]


def _index_names(tmp_path, body):
    repo = _repo(tmp_path, schema=None, migrations={OLD: "create_table :posts do |t|\n      t.string :title\n    end\n    " + body})
    return [i["name"] for i in extract_schema(repo, ["db/migrate"])["indexes"]]


@pytest.mark.parametrize("removal", ["[:title, :id]", "column: [:title, :id]"])
def test_an_index_on_several_columns_is_removed(tmp_path, removal):
    assert _index_names(tmp_path, f"add_index :posts, [:title, :id]\n    remove_index :posts, {removal}") == []


def test_an_index_on_several_columns_has_the_name_rails_gives_it(tmp_path):
    assert _index_names(tmp_path, "add_index :posts, [:title, :id]") == ["index_posts_on_title_and_id"]


@pytest.mark.parametrize("removal", [":title", "column: :title", "name: 'idx_t'", "column: :title, name: 'idx_t'"])
def test_a_named_index_is_removed_by_its_column(tmp_path, removal):
    body = "add_index :posts, :title, name: 'idx_t'\n    add_index :posts, [:title, :id], name: 'both'"
    assert _index_names(tmp_path, f"{body}\n    remove_index :posts, {removal}") == ["both"]


def test_unique_constraints_in_the_schema_file(tmp_path):
    body = POSTS.replace("  end\n", '    t.unique_constraint ["email"], name: "one"\n    t.unique_constraint ["title", "shop_id"], name: "two"\n'
                                    '    t.exclusion_constraint "shop_id WITH =", name: "three"\n  end\n')
    result = extract_schema(_repo(tmp_path, schema=_schema(body)), ["db/migrate"])
    assert [n for n, c in _tables(result)["posts"].items() if c["unique"]] == ["id", "email"]
    assert [(u["line"], u["statement"]) for u in result["unsupported"]] == [
        (9, 'unique_constraint on posts not modeled: ["title", "shop_id"]'),
        (10, 'exclusion_constraint on posts not modeled: "shop_id WITH ="'),
    ]


@pytest.mark.parametrize("version", [":version => 20260102000000", "version: 20260102000000", ":version=>2026_01_02_000000"])
def test_the_ways_a_schema_file_gives_its_version(tmp_path, version):
    schema = _schema(POSTS, f"ActiveRecord::Schema.define({version}) do")
    result = extract_schema(_repo(tmp_path, schema=schema, migrations={OLD: CREATE_COMMENTS}), ["db/migrate"])
    assert list(_tables(result)) == ["posts"]


DAMAGED = _schema(POSTS + '  create_table "comments" do |t|\n    t.string "body\n')
NOT_DUMPED = _schema(POSTS + '# Could not dump table "comments" because of following StandardError\n#   Unknown type\n\n')


INCOMPLETE = ["the schema file is incomplete, so tables may be missing"]


@pytest.mark.parametrize("schema", [DAMAGED, NOT_DUMPED], ids=["damaged", "not dumped"])
def test_an_incomplete_schema_file_is_read_along_with_every_migration(tmp_path, schema):
    repo = _repo(tmp_path, schema=schema, migrations={
        OLD: CREATE_COMMENTS + "\n    create_table :posts do |t|\n      t.string :gone\n      t.index :gone\n    end"
             "\n    add_foreign_key :posts, :gones, column: :gone\n    add_foreign_key :comments, :posts, column: :post_id",
        "20270101000000_b.rb": "add_column :posts, :newer, :string",
    })
    result = extract_schema(repo, ["db/migrate"])
    tables = _tables(result)
    assert list(tables["comments"]) == ["id", "body"]
    assert list(tables["posts"]) == ["id", "title", "email", "person_id", "shop_id", "basket_id", "newer"]
    assert (result["indexes"], _relations(result)) == ([], [("comments", "post_id", "posts", "id")])
    assert [u["statement"] for u in result["unsupported"]] == INCOMPLETE


def test_an_incomplete_schema_file_replaces_a_foreign_key_instead_of_repeating_it(tmp_path):
    schema = NOT_DUMPED.replace("\nend\n", '\n  add_foreign_key "posts", "people", on_delete: :cascade\nend\n')
    repo = _repo(tmp_path, schema=schema, migrations={
        OLD: "create_table :posts do |t|\n    end\n    add_foreign_key :posts, :people, column: :person_id"})
    assert [(r["from_column"], r["on_delete"]) for r in extract_schema(repo, ["db/migrate"])["relations"]] == [("person_id", "CASCADE")]


def test_an_incomplete_schema_file_without_migrations(tmp_path):
    result = extract_schema(_repo(tmp_path, schema=NOT_DUMPED), ["db/migrate"])
    assert list(_tables(result)) == ["posts"]
    assert [u["statement"] for u in result["unsupported"]] == INCOMPLETE


def test_check_constraints_outside_the_table(tmp_path):
    schema = _schema(POSTS + '  add_check_constraint "posts", "shop_id > 0", name: "shop", validate: false\n')
    posts = extract_schema(_repo(tmp_path, schema=schema), ["db/migrate"])["tables"][0]
    assert [(c["name"], c["expression"]) for c in posts["checks"]] == [("shop", "shop_id > 0")]


@pytest.mark.parametrize(("table", "column"), [
    ("people", "person_id"), ("staff_people", "staff_person_id"), ("children", "child_id"), ("categories", "category_id"),
    ("movies", "movie_id"), ("statuses", "status_id"), ("houses", "house_id"), ("boxes", "box_id"), ("analyses", "analysis_id"),
    ("wolves", "wolf_id"), ("knives", "knife_id"), ("indices", "index_id"), ("matrices", "matrix_id"), ("media", "medium_id"),
    ("quizzes", "quiz_id"), ("news", "news_id"), ("users", "user_id"),
])
def test_a_foreign_key_without_a_column(tmp_path, table, column):
    schema = _schema(f'  create_table "{table}" do |t|\n  end\n  create_table "links" do |t|\n    t.bigint "{column}"\n  end\n'
                     f'  add_foreign_key "links", "{table}"\n')
    result = extract_schema(_repo(tmp_path, schema=schema), ["db/migrate"])
    assert (_relations(result), result["unsupported"]) == ([("links", column, table, "id")], [])


def test_a_foreign_key_whose_column_is_not_there_is_named_as_not_read(tmp_path):
    schema = _schema(POSTS + '  create_table "oddities" do |t|\n  end\n  add_foreign_key "posts", "oddities"\n')
    result = extract_schema(_repo(tmp_path, schema=schema), ["db/migrate"])
    assert result["relations"] == []
    assert [u["statement"] for u in result["unsupported"]] == ["foreign key from posts to oddities: its column could not be worked out"]


def test_a_schema_file_without_a_migration_folder(tmp_path):
    (tmp_path / "db").mkdir()
    (tmp_path / "db/schema.rb").write_text(_schema(POSTS))
    assert list(_tables(extract_schema(tmp_path, []))) == ["posts"]


KEYS = 'column: ["shop_id", "basket_id"], primary_key: ["shop_id", "id"]'
PAIRS = [("posts", "basket_id", "carts", "id"), ("posts", "person_id", "people", "id"), ("posts", "shop_id", "carts", "shop_id")]


def test_a_foreign_key_on_two_columns_in_the_schema_file(tmp_path):
    schema = _schema(POSTS + f'  add_foreign_key "posts", "carts", {KEYS}\n  add_foreign_key "posts", "people"\n')
    assert _relations(extract_schema(_repo(tmp_path, schema=schema), ["db/migrate"])) == PAIRS


@pytest.mark.parametrize("body", [
    f'create_table :posts do |t|\n    end\n    add_foreign_key "posts", "carts", {KEYS}\n    add_foreign_key "posts", "people", column: "person_id"',
    f'create_table :posts do |t|\n      t.foreign_key "carts", {KEYS}\n      t.foreign_key "people", column: "person_id"\n    end',
    f'create_table :posts do |t|\n    end\n    change_table :posts do |t|\n      t.foreign_key "carts", {KEYS}\n      t.foreign_key "people", column: "person_id"\n    end',
])
def test_a_foreign_key_on_two_columns_in_a_migration(tmp_path, body):
    assert _relations(extract_schema(_repo(tmp_path, schema=None, migrations={OLD: body}), ["db/migrate"])) == PAIRS


@pytest.mark.parametrize("options", ['column: ["shop_id", "basket_id"]', "column: KEY", 'column: ["a", "b"], primary_key: ["id"]'])
def test_a_foreign_key_that_cannot_be_paired_is_named_as_not_read(tmp_path, options):
    body = f'create_table :posts do |t|\n    end\n    add_foreign_key "posts", "carts", {options}\n    add_foreign_key "posts", "people", column: "person_id"'
    result = extract_schema(_repo(tmp_path, schema=None, migrations={OLD: body}), ["db/migrate"])
    assert _relations(result) == [("posts", "person_id", "people", "id")]
    assert [u["statement"] for u in result["unsupported"]] == ["foreign key from posts to carts: its columns could not be read"]


def test_sql_migrations_older_than_the_schema_file_are_not_applied_again(tmp_path):
    repo = _repo(tmp_path, schema=_schema(POSTS))
    for name, column in (("20240101000000_x.sql", "old"), ("20270101000000_y.sql", "new"), ("helper.sql", "unnumbered")):
        (repo / "db/migrate" / name).write_text(f"ALTER TABLE posts ADD COLUMN {column} int;\nSELECT 1;")
    result = extract_schema(repo, ["db/migrate"])
    assert list(_tables(result)["posts"])[-1] == "new" and "old" not in _tables(result)["posts"] and "unnumbered" not in _tables(result)["posts"]
    assert result["sources"] == ["db/migrate/20270101000000_y.sql", "db/schema.rb"]
    assert {u["file"] for u in result["unsupported"]} <= {"db/migrate/20270101000000_y.sql"}


def test_sql_migrations_without_a_schema_file_are_all_applied(tmp_path):
    repo = _repo(tmp_path, schema=None)
    (repo / "db/migrate/20240101000000_x.sql").write_text("CREATE TABLE posts (id int);")
    assert list(_tables(extract_schema(repo, ["db/migrate"]))) == ["posts"]
