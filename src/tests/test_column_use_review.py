"""Ordinary changes that must not be called "still used", and what must be said when nothing could be looked at."""

import json
import time

import pytest

from aletheore.column_use import column_use, dropped_column_uses
from aletheore.column_use.link import link_columns
from aletheore.column_use.models import SourceFile, code_files, find_models
from aletheore.diff_symbols import FileChange, Hunk

SCHEMA = {"tables": [{"name": t, "columns": [{"name": c} for c in cols]} for t, cols in {
    "users": ["id", "nick", "email"], "posts": ["id", "category", "owner_id", "creator_id", "nick"], "customers": ["id", "email"],
    "api_check": ["id", "nick", "owner_id"]}.items()]}


def write(repo, files):
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)


def links(repo, files, wanted, only=None):
    write(repo, files)
    found, _ = code_files(repo)
    uses = link_columns(found, find_models(found, SCHEMA), {tuple(wanted.split("."))})
    return [(u.link, u.certainty) for u in uses if only is None or u.file == only]


def certain(repo, files, wanted):
    return [kind for kind, certainty in links(repo, files, wanted) if certainty == "used"]


POST = "class Post < ApplicationRecord\n  {}\nend\n"
RUBY_USER = {"app/models/user.rb": "class User < ApplicationRecord\nend\n"}
PHP = "<?php\nnamespace App\\Models;\nclass {} extends Model {{ {} }}\n"
CHECK = {"api/models.py": "class Check(models.Model):\n    pass\n"}


# ---- relations

@pytest.mark.parametrize("code", ["Post.find(1).category.name", "Post.includes(:category)"])
def test_a_relation_that_took_the_columns_name_is_only_possible(tmp_path, code):
    files = {"app/models/post.rb": POST.format("belongs_to :category"), "app/x.rb": code}
    assert [certainty for _, certainty in links(tmp_path, files, "posts.category")] == ["possible"]


@pytest.mark.parametrize("files", [
    {"app/models/post.rb": POST.format("has_one :owner, through: :membership"), "app/x.rb": "Post.find(1).owner"},
    {"app/models/post.rb": POST.format("belongs_to :owner, foreign_key: :creator_id"), "app/x.rb": "Post.find(1).owner"},
    {"app/Post.php": PHP.format("Post", "public function owner() { return $this->hasOne(User::class); }"), "app/X.php": "<?php\nPost::find(1)->owner;"},
    {"app/Post.php": PHP.format("Post", "public function owner() { return $this->belongsTo(User::class, 'creator_id'); }"),
     "app/X.php": "<?php\nPost::find(1)->owner;"},
])
def test_only_the_relation_that_holds_the_key_uses_it(tmp_path, files):
    assert links(tmp_path, files, "posts.owner_id") == []


@pytest.mark.parametrize("files", [
    {"app/models/post.rb": POST.format("belongs_to :owner, foreign_key: :creator_id"), "app/x.rb": "Post.find(1).owner"},
    {"app/Post.php": PHP.format("Post", "public function owner() { return $this->belongsTo(User::class, 'creator_id'); }"),
     "app/X.php": "<?php\nPost::find(1)->owner;"},
])
def test_a_relation_uses_the_key_it_names(tmp_path, files):
    assert ("object", "used") in links(tmp_path, files, "posts.creator_id")


def test_a_many_to_many_field_is_a_use_unless_it_replaced_the_column(tmp_path):
    files = {"api/models.py": "class Check(models.Model):\n    nick = models.ManyToManyField('Tag')\n", "api/x.py": "Check.objects.get(id=1).nick.all()"}
    assert ("object", "used") in links(tmp_path, files, "api_check.nick")
    found, _ = code_files(tmp_path)
    uses = link_columns(found, find_models(found, SCHEMA), {("api_check", "nick")}, dropped={("api_check", "nick"): None})
    assert {u.certainty for u in uses} == {"possible"}


def test_a_backref_from_a_list_holds_the_key(tmp_path):
    files = {"db.py": ("class User(Base):\n    __tablename__ = 'users'\n    posts = relationship('Post', backref='owner')\n"
                       "class Post(Base):\n    __tablename__ = 'posts'\n    owner_id = Column(ForeignKey('users.id'))\n"),
             "x.py": "p = session.query(Post).first()\np.owner.nick"}
    assert ("object", "used") in links(tmp_path, files, "posts.owner_id", only="x.py")


def test_a_column_property_around_a_column_is_the_column(tmp_path):
    files = {"db.py": "class User(Base):\n    __tablename__ = 'users'\n    nick = column_property(Column(String))\n", "x.py": "session.query(User.nick)"}
    assert ("query", "used") in links(tmp_path, files, "users.nick", only="x.py")


# ---- computed values

@pytest.mark.parametrize("code", [
    "Check.objects.annotate(nick=Count('x')).order_by('-nick')",
    "for c in Check.objects.annotate(nick=Count('x')):\n    print(c.nick)",
    "Check.objects.values(nick=F('x'))",
])
def test_a_computed_value_in_django_is_not_the_column(tmp_path, code):
    assert links(tmp_path, {**CHECK, "api/x.py": code}, "api_check.nick") == []


def test_a_computed_value_in_rails_and_laravel_is_not_the_column(tmp_path):
    assert links(tmp_path, {**RUBY_USER, "app/x.rb": "User.select('count(*) as nick').order(:nick).each { |u| u.nick }"}, "users.nick") == []
    assert links(tmp_path, {"app/User.php": PHP.format("User", ""), "app/X.php": (
        "<?php\nuse App\\Models\\User;\nUser::selectRaw('count(*) as nick')->orderBy('nick');\nUser::select('id as nick')->orderBy('nick');")}, "users.nick") == []


def test_the_column_inside_the_computation_still_counts(tmp_path):
    assert certain(tmp_path, {**CHECK, "api/x.py": "Check.objects.annotate(n=Count('nick'))"}, "api_check.nick") == ["query"]
    assert certain(tmp_path, {**RUBY_USER, "app/x.rb": "User.select('lower(nick) as n')"}, "users.nick") == ["query"]


# ---- a member of the class with the column's name

@pytest.mark.parametrize("files", [
    {"db.py": "class User(Base):\n    __tablename__ = 'users'\n    @hybrid_property\n    def nick(self):\n        return 1\n", "x.py": "session.query(User).filter(User.nick == 1)"},
    {"db.py": "class User(Base):\n    __tablename__ = 'users'\n    nick = association_proxy('a', 'b')\n    def f(self):\n        return self.nick\n"},
    {"db.py": "class User(Base):\n    __tablename__ = 'users'\n    nick = property(f)\n    def g(self):\n        return self.nick\n"},
    {"app/models/user.rb": "class User < ApplicationRecord\n  alias_attribute :nick, :label\nend\n", "app/x.rb": "User.where(nick: 1)"},
    {"app/User.php": PHP.format("User", "public function getNickAttribute() { return 1; }"), "app/X.php": "<?php\nUser::all()->pluck('nick');"},
])
def test_a_member_that_answers_for_the_column_is_only_possible(tmp_path, files):
    assert {certainty for _, certainty in links(tmp_path, files, "users.nick")} == {"possible"}


def test_a_plain_method_does_not_hide_a_query(tmp_path):
    files = {"app/models/user.rb": "class User < ApplicationRecord\n  def nick\n    super.strip\n  end\nend\n", "app/x.rb": "User.where(nick: 1)"}
    assert ("query", "used") in links(tmp_path, files, "users.nick")


# ---- other libraries' classes

@pytest.mark.parametrize(("name", "code"), [
    ("app/x.rb", "c = Stripe::Customer.create(email: 'x')\nputs c.email"),
    ("app/X.php", "<?php\n$c = \\Stripe\\Customer::create(['email' => 1]);\n$c->email;"),
    ("app/X.php", "<?php\nuse Stripe\\Customer;\n$c = Customer::create(['email' => 1]);\n$c->email;"),
])
def test_a_class_of_another_library(tmp_path, name, code):
    model = {"app/models/customer.rb": "class Customer < ApplicationRecord\nend\n"} if name.endswith("rb") else {"app/Customer.php": PHP.format("Customer", "")}
    assert certain(tmp_path, {**model, name: code}, "customers.email") == []


PY_USER = {"app/__init__.py": "", "app/models.py": "class User(Base):\n    __tablename__ = 'users'\n", "app/schemas.py": "class User(BaseModel):\n    email: str\n",
           "app/api.py": "from app.models import User\n"}


@pytest.mark.parametrize("code", [
    "from schemas import User\ndef f(u: User):\n    return u.email",
    "from app import schemas\ndef f(u: schemas.User):\n    return u.email",
    "from github import User\nUser(email=1).email",
])
def test_a_python_class_of_the_same_name(tmp_path, code):
    assert certain(tmp_path, {**PY_USER, "app/x.py": code}, "users.email") == []


@pytest.mark.parametrize("code", [
    "from app.models import User\ndef f(u: User):\n    return u.email",
    "from .models import User\ndef f(u: User):\n    return u.email",
    "from app.api import User\ndef f(u: User):\n    return u.email",
    "from app.models import User as Person\ndef f(u: Person):\n    return u.email",
    "from app import models\ndef f(u: models.User):\n    return u.email",
    "from installed_name.models import (\n    User,\n)\ndef f(u: User):\n    return u.email",
])
def test_the_models_own_import_paths(tmp_path, code):
    assert certain(tmp_path, {**PY_USER, "app/x.py": code}, "users.email") == ["object"]


def test_the_models_own_namespaces(tmp_path):
    files = {"app/models/billing/customer.rb": "module Billing\n  class Customer < ApplicationRecord\n  end\nend\n", "app/x.rb": "Billing::Customer.where(email: 1)"}
    assert certain(tmp_path, files, "customers.email") == ["query"]
    files = {"app/User.php": PHP.format("User", ""), "app/X.php": "<?php\nuse App\\Models\\User as Person;\nPerson::where('email', 1);\n\\App\\Models\\User::where('email', 1);"}
    assert certain(tmp_path / "php", files, "users.email") == ["query", "query"]


# ---- variables, placeholders, odd files

@pytest.mark.parametrize("body", ["nick ||= 3\n    nick", "nick, b = 1, 2\n    nick", "for nick in [1]\n      nick\n    end",
                                  "begin\n      1\n    rescue => nick\n      nick\n    end", "case b\n    in {nick:}\n      nick\n    end"])
def test_a_ruby_variable_with_the_columns_name(tmp_path, body):
    assert certain(tmp_path, {"app/models/user.rb": f"class User < ApplicationRecord\n  def f(b)\n    {body}\n  end\nend\n"}, "users.nick") == []


@pytest.mark.parametrize("code", ["for i, c in enumerate(z):\n    c.nick", "with open(z) as c:\n    c.nick", "try:\n    pass\nexcept E as c:\n    c.nick",
                                  "if (c := z()):\n    c.nick"])
def test_a_python_variable_that_is_given_something_else(tmp_path, code):
    assert certain(tmp_path, {**CHECK, "api/x.py": f"c = Check.objects.get(id=1)\n{code}"}, "api_check.nick") == []


def test_a_placeholder_is_not_a_column(tmp_path):
    assert links(tmp_path, {**RUBY_USER, "app/x.rb": "User.where('id = :nick', nick: 1)"}, "users.nick") == []


@pytest.mark.parametrize(("name", "language", "text"), [("a.html", "html", "{% " * 10_000), ("a.html", "html", "{{ " * 10_000), ("a.erb", "erb", "<% " * 10_000),
                                                        ("a.html", "html", "{{ user.nick }}\n" * 20_000)])
def test_odd_templates_are_read_in_linear_time(tmp_path, name, language, text):
    files = [SourceFile("models.py", "python", b"class User(Base):\n    __tablename__ = 'users'\n")]
    models = find_models(files, SCHEMA)
    started = time.process_time()
    link_columns([SourceFile(name, language, text.encode() + b" nick")], models, {("users", "nick")})
    assert time.process_time() - started < 1.5


# ---- from the migration to the answer

DJANGO = "from django.db import migrations, models\n\nclass Migration(migrations.Migration):\n    operations = [\n        {}\n    ]\n"
FK = 'models.ForeignKey(to="api.user", on_delete=models.CASCADE)'
FIRST = {"api/migrations/__init__.py": "", "api/migrations/0001_initial.py": DJANGO.format(
    f'migrations.CreateModel(name="Check", fields=[("id", models.AutoField(primary_key=True)), ("owner", {FK}), ("nick", models.TextField())]),'
    '\n        migrations.CreateModel(name="User", fields=[("id", models.AutoField(primary_key=True))]),')}
CODE = {"api/models.py": "class User(models.Model):\n    pass\nclass Check(models.Model):\n    pass\n",
        "api/views.py": "Check.objects.filter(owner_id=1)\nCheck.objects.filter(owner=1)\nCheck.objects.get(id=1).owner\n"}


def dropped(repo, old, new):
    write(repo, {**old, **new})
    return dropped_column_uses(repo, [FileChange(name, None, "added", [Hunk(0, 0, 1, 1)]) for name in new])


@pytest.mark.parametrize("operation", ['migrations.RemoveField(model_name="check", name="owner"),', 'migrations.RemoveField("check", "owner"),'])
def test_a_dropped_django_foreign_key(tmp_path, operation):
    found = dropped(tmp_path, {**FIRST, **CODE}, {"api/migrations/0002_x.py": DJANGO.format(operation)})
    assert [(c["table"], c["column"], [u["line"] for u in c["used"]]) for c in found["columns"]] == [("api_check", "owner_id", [1, 2, 3])]


def test_a_renamed_django_foreign_key(tmp_path):
    found = dropped(tmp_path, FIRST, {"api/migrations/0002_x.py": DJANGO.format('migrations.RenameField(model_name="check", old_name="owner", new_name="boss"),')})
    assert [(c["column"], c["renamed_to"]) for c in found["columns"]] == [("owner_id", "boss_id")]


def test_a_django_foreign_key_that_is_made_again(tmp_path):
    operations = f'migrations.RemoveField(model_name="check", name="owner"),\n        migrations.AddField(model_name="check", name="owner", field={FK}),'
    assert dropped(tmp_path, {**FIRST, **CODE}, {"api/migrations/0002_x.py": DJANGO.format(operations)})["columns"] == []


RAILS = "class C{0} < ActiveRecord::Migration[7.0]\n{1}\nend\n"
USERS = {"db/migrate/20240101000000_c1.rb": RAILS.format(1, (
    "  def change\n    create_table :users do |t|\n      t.string :nick\n      t.string :email\n      t.references :team\n      t.timestamps\n    end\n  end"))}


@pytest.mark.parametrize("body", ["  def self.up\n    add_column :users, :foo, :string\n  end\n  def self.down\n    remove_column :users, :foo\n  end",
                                  "  def change\n    revert do\n      remove_column :users, :foo, :string\n    end\n  end"])
def test_the_rollback_of_a_rails_migration_is_not_a_drop(tmp_path, body):
    assert dropped(tmp_path, USERS, {"db/migrate/20240102000000_c2.rb": RAILS.format(2, body)})["columns"] == []


@pytest.mark.parametrize(("up", "down"), [("-- +goose Up", "-- +goose Down"), ("-- migrate:up", "-- migrate:down"), ("-- +migrate Up", "-- +migrate Down")])
def test_the_rollback_half_of_a_sql_file_is_not_a_drop(tmp_path, up, down):
    old = {"migrations/001_a.sql": "CREATE TABLE users (id int, nick text);\n"}
    new = {"migrations/002_b.sql": f"{up}\nALTER TABLE users ADD COLUMN foo text;\n{down}\nALTER TABLE users DROP COLUMN foo;\n"}
    assert dropped(tmp_path, old, new)["columns"] == []
    assert column_use(tmp_path, "users.foo")["used"] == []  # the schema has it too


@pytest.mark.parametrize(("line", "expected"), [
    ("remove_columns :users, :nick, :email", ["nick", "email"]), ("remove_reference :users, :team", ["team_id"]),
    ("remove_belongs_to :users, :team", ["team_id"]), ("remove_timestamps :users", ["created_at", "updated_at"]),
    ("change_table(:users) { |t| t.remove_references :team }", ["team_id"])])
def test_more_ways_to_drop_in_rails(tmp_path, line, expected):
    found = dropped(tmp_path, USERS, {"db/migrate/20240102000000_c2.rb": RAILS.format(2, f"  def change\n    {line}\n  end")})
    assert [c["column"] for c in found["columns"]] == expected


LARAVEL = "<?php\nreturn new class extends Migration {{\n  public function up() {{ {} }}\n  public function down() {{}}\n}};\n"
LARAVEL_USERS = {"database/migrations/2024_01_01_000000_a.php": LARAVEL.format(
    "Schema::create('users', function (Blueprint $t) { $t->id(); $t->string('nick'); $t->foreignId('team_id'); $t->timestamps(); $t->softDeletes(); });")}


@pytest.mark.parametrize(("call", "expected"), [("dropConstrainedForeignId('team_id')", ["team_id"]), ("removeColumn('nick')", ["nick"]),
                                                ("dropSoftDeletes()", ["deleted_at"]), ("dropTimestamps()", ["created_at", "updated_at"])])
def test_more_ways_to_drop_in_laravel(tmp_path, call, expected):
    body = f"Schema::table('users', function (Blueprint $t) {{ $t->{call}; }});"
    found = dropped(tmp_path, LARAVEL_USERS, {"database/migrations/2024_01_02_000000_b.php": LARAVEL.format(body)})
    assert [c["column"] for c in found["columns"]] == expected


@pytest.mark.parametrize(("old", "name", "text"), [
    (USERS, "db/migrate/20240102000000_c2.rb", RAILS.format(2, "  def change\n    %i[nick email].each { |c| remove_column :users, c }\n  end")),
    (LARAVEL_USERS, "database/migrations/2024_01_02_000000_b.php", LARAVEL.format("DB::statement('ALTER TABLE users DROP COLUMN nick');")),
    (FIRST, "api/migrations/0002_x.py", DJANGO.format(
        'migrations.SeparateDatabaseAndState(state_operations=[migrations.RemoveField(model_name="check", name="nick")]),'))])
def test_a_drop_that_cannot_be_read_is_named(tmp_path, old, name, text):
    found = dropped(tmp_path, old, {name: text})
    assert found["columns"] == [] and any(name in limit and "could not be followed" in limit for limit in found["limits"])


def test_an_index_that_cannot_be_read_is_not_worth_a_word(tmp_path):
    body = "Schema::table('users', function (Blueprint $t) { $t->dropForeign(['team_id']); });"
    assert dropped(tmp_path, LARAVEL_USERS, {"database/migrations/2024_01_02_000000_b.php": LARAVEL.format(body)})["limits"] == []


def test_a_table_without_a_model_is_named(tmp_path):
    write(tmp_path, {**USERS, "app/x.rb": "User.where(nick: 1)"})
    assert any("no model was found for table users" in limit for limit in column_use(tmp_path, "users.nick")["limits"])


def test_a_model_file_that_cannot_be_followed_is_counted(tmp_path):
    deep = "class User < ApplicationRecord\n" + "module A\n" * 3000 + "end\n" * 3000 + "end\n"
    write(tmp_path, {**USERS, "app/models/user.rb": deep})
    assert any("app/models/user.rb" in limit for limit in column_use(tmp_path, "users.nick")["limits"])


def test_the_mcp_answer_keeps_to_its_limit(tmp_path):
    from aletheore.change_impact import change_impact

    write(tmp_path, {**USERS, **RUBY_USER, "app/x.rb": "User.where(nick: 1)\n" * 50,
                     "db/migrate/20240102000000_c2.rb": RAILS.format(2, "  def change\n    remove_column :users, :nick\n  end")})
    result = change_impact({"repository": {"modules": []}}, tmp_path, limit=5, check_columns=True,
                           changes=[FileChange("db/migrate/20240102000000_c2.rb", None, "added", [Hunk(0, 0, 1, 1)])])
    column = result["dropped_columns"][0]
    assert (len(column["used"]), column["used_total"]) == (5, 50)
    assert len(json.dumps(result["dropped_columns"])) < 3000


def test_a_php_catch_without_a_variable_forgets_nothing(tmp_path):
    code = "<?php\nuse App\\Models\\User;\nfunction f(User $u) { try { g(); } catch (E) { return $u->nick; } }"
    assert certain(tmp_path, {"app/User.php": PHP.format("User", ""), "app/X.php": code}, "users.nick") == ["object"]


def test_a_relationship_that_names_its_key_in_a_string(tmp_path):
    files = {"db.py": ("class User(Base):\n    __tablename__ = 'users'\nclass Post(Base):\n    __tablename__ = 'posts'\n    creator_id = Column(Integer)\n"
                       "    owner = relationship('User', uselist=False, foreign_keys='[Post.creator_id]')\n    creator: Mapped['User'] = relationship(foreign_keys='[Post.creator_id]')\n"),
             "x.py": "joinedload(Post.creator)"}
    assert ("query", "used") in links(tmp_path, files, "posts.creator_id", only="x.py")


@pytest.mark.parametrize("line, name", [
    ("from api import models", "models.Check"), ("from . import models", "models.Check"), ("from api import models as m", "m.Check"),
    ("import api.models", "api.models.Check")])
@pytest.mark.parametrize("use, link", [
    ("{}.objects.filter(nick=1)", "query"), ("{}(nick=1)", "query"), ("{}.objects.get(id=1).nick", "object"), ("u = {}.objects.get(id=1)\nu.nick", "object"),
    ("get_object_or_404({}, nick=1)", "query"), ("session.query({}.nick)", "query")])
def test_a_model_named_through_its_module(tmp_path, line, name, use, link):
    files = {"api/__init__.py": "", "api/models.py": "class Check(models.Model):\n    nick = models.CharField(max_length=9)\n",
             "api/x.py": f"{line}\n{use.format(name)}\n"}
    assert links(tmp_path, files, "api_check.nick", only="api/x.py") == [(link, "used")]


@pytest.mark.parametrize("code", [
    "import stripe\nstripe.Check.objects.filter(nick=1)", "import stripe\nstripe.Check(nick=1)",
    "from api import models\ndef f(models):\n    return models.Check(nick=1)", "def f(self):\n    return self.Check(nick=1)"])
def test_a_class_of_another_module_is_not_the_model(tmp_path, code):
    files = {"api/__init__.py": "", "api/models.py": "class Check(models.Model):\n    nick = models.CharField(max_length=9)\n", "api/x.py": code}
    assert links(tmp_path, files, "api_check.nick", only="api/x.py") == []


@pytest.mark.parametrize("extra, use, expected", [
    ("import stripe\n", "import stripe\nstripe.Check.objects.filter(nick=1)", []),  # billing/stripe.py is not the library
    ("import stripe\nfrom api.models import Check\n", "import stripe\nstripe.Check.objects.filter(nick=1)", []),
    ("import stripe\n", "import stripe\ndef f(c: stripe.Check):\n    return c.nick", []),
    ("from api.models import Check\n", "from billing import stripe\nstripe.Check.objects.filter(nick=1)", [("query", "used")]),
    ("from api.models import *\n", "from billing.stripe import Check\nCheck.objects.filter(nick=1)", [("query", "used")])])
def test_a_file_with_the_name_of_a_library(tmp_path, extra, use, expected):
    files = {"api/__init__.py": "", "api/models.py": "class Check(models.Model):\n    nick = models.CharField(max_length=9)\n",
             "billing/__init__.py": "", "billing/stripe.py": extra, "billing/x.py": use}
    assert links(tmp_path, files, "api_check.nick", only="billing/x.py") == expected


def test_a_remark_about_the_down_migration_does_not_hide_the_rest_of_the_file():
    from aletheore.schema_map import sql_events_from_text

    def tables(text):
        return [e["table"] for e in sql_events_from_text(text, "migrations/1.sql")[0] if e["kind"] == "create_table"]

    create = "CREATE TABLE users (id int);\n"
    assert tables(f"-- Down migration is in 001.down.sql\n{create}") == ["users"]
    assert tables(f"-- Down Migration\n{create}") == []
    assert tables(f"-- Up Migration\r\n{create}-- Down Migration\r\nCREATE TABLE old (id int);\r\n") == ["users"]
