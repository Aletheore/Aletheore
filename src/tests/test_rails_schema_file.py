"""Rails apps squash old migrations away, so db/schema.rb is the only full
description of the database. These tests cover reading it."""

from aletheore.schema_map import extract_schema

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
    (repo / "db/schema.rb").symlink_to(tmp_path / "outside.rb")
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
