"""Which class is which database table, and what its relations and own members are."""

from aletheore.column_use.models import code_files, find_models


def schema(**tables):
    return {"tables": [{"name": t, "columns": [{"name": c} for c in cols]} for t, cols in tables.items()]}


def models(repo, files, **tables):
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    found, _ = code_files(repo)
    return find_models(found, schema(**tables))


def test_django_table_names(tmp_path):
    got = models(tmp_path, {"api/models.py": (
        "from django.db import models\nclass Check(models.Model):\n    enabled = models.BooleanField()\n"
        "class Ping(models.Model):\n    class Meta:\n        db_table = 'pings'\n")}, api_check=["enabled"], pings=["n"])
    assert {n: m.table for n, m in got.items()} == {"Check": "api_check", "Ping": "pings"}
    assert got["Check"].columns == {"enabled"} and got["Check"].file == "api/models.py"


def test_sqlalchemy_table_names(tmp_path):
    got = models(tmp_path, {"app/db.py": (
        "class User(Base):\n    __tablename__ = 'people'\n    nick = Column(String)\n"
        "class Admin(User):\n    pass\n")}, people=["nick"])
    assert {n: m.table for n, m in got.items()} == {"User": "people", "Admin": "people"}


def test_rails_table_names(tmp_path):
    got = models(tmp_path, {
        "app/models/category.rb": "class Category < ApplicationRecord\nend\n",
        "app/models/person.rb": "class Person < ActiveRecord::Base\n  self.table_name = 'humans'\nend\n",
        "app/models/account/entry.rb": "class Account::Entry < ApplicationRecord\nend\n",
        "app/models/special.rb": "class Special < Category\nend\n",
    }, categories=["name"], humans=["n"], account_entries=["date"])
    assert {n: m.table for n, m in got.items()} == {
        "Category": "categories", "Person": "humans", "Entry": "account_entries", "Special": "categories"}


def test_laravel_table_names(tmp_path):
    got = models(tmp_path, {
        "app/PageRevision.php": "<?php\nnamespace App;\nclass PageRevision extends Model {}\n",
        "app/Log.php": "<?php\nclass Log extends Model { protected $table = 'activities'; }\n",
    }, page_revisions=["type"], activities=["extra"])
    assert {n: m.table for n, m in got.items()} == {"PageRevision": "page_revisions", "Log": "activities"}


def test_relations(tmp_path):
    django = models(tmp_path / "a", {"api/models.py": (
        "class User(models.Model):\n    email = models.TextField()\n"
        "class Check(models.Model):\n    owner = models.ForeignKey(User, models.CASCADE, related_name='checks')\n"
        "    tags = models.ManyToManyField('Tag')\n"
        "class Tag(models.Model):\n    pass\n"
        "class Ping(models.Model):\n    check = models.ForeignKey('Check', models.CASCADE)\n")},
        api_user=["email"], api_check=["owner_id"], api_tag=["id"], api_ping=["check_id"])
    assert django["Check"].one == {"owner": "User"} and django["Check"].many == {"tags": "Tag", "ping_set": "Ping"}
    assert django["User"].many == {"checks": "Check"}

    alchemy = models(tmp_path / "b", {"db.py": (
        "class User(Base):\n    __tablename__ = 'users'\n    posts = relationship('Post', back_populates='author')\n"
        "class Post(Base):\n    __tablename__ = 'posts'\n    author_id = Column(ForeignKey('users.id'))\n"
        "    author: Mapped['User'] = relationship('User', back_populates='posts')\n")}, users=["id"], posts=["author_id"])
    assert alchemy["Post"].one == {"author": "User"} and alchemy["User"].many == {"posts": "Post"}

    rails = models(tmp_path / "c", {
        "app/models/user.rb": "class User < ApplicationRecord\n  has_many :stories\n  has_one :key, class_name: 'ApiKey'\nend\n",
        "app/models/story.rb": "class Story < ApplicationRecord\n  belongs_to :author, class_name: 'User'\nend\n",
        "app/models/api_key.rb": "class ApiKey < ApplicationRecord\nend\n",
    }, users=["id"], stories=["author_id"], api_keys=["id"])
    assert rails["User"].many == {"stories": "Story"} and rails["User"].one == {"key": "ApiKey"}
    assert rails["Story"].one == {"author": "User"}

    laravel = models(tmp_path / "d", {
        "app/Book.php": "<?php\nclass Book extends Model { public function pages() { return $this->hasMany(Page::class); } }\n",
        "app/Page.php": "<?php\nclass Page extends Model { public function book() { return $this->belongsTo(Book::class); } }\n",
    }, books=["id"], pages=["book_id"])
    assert laravel["Book"].many == {"pages": "Page"} and laravel["Page"].one == {"book": "Book"}


def test_members_include_accessors_and_inherited_ones(tmp_path):
    python = models(tmp_path / "a", {
        "api/mixins.py": "class Named:\n    @property\n    def label(self):\n        return 1\n",
        "api/models.py": "class Check(Named, models.Model):\n    @property\n    def file_type(self):\n        return 1\n",
    }, api_check=["id"])
    assert {"label", "file_type"} <= python["Check"].members

    ruby = models(tmp_path / "b", {
        "app/models/concerns/syncable.rb": (
            "module Syncable\n  extend ActiveSupport::Concern\n  included do\n    has_many :syncs\n  end\n"
            "  def last_synced_at\n  end\nend\n"),
        "app/models/sync.rb": "class Sync < ApplicationRecord\nend\n",
        "app/models/account.rb": (
            "class Account < ApplicationRecord\n  include Syncable\n  monetize :balance_cents\n  attr_accessor :key\n"
            "  delegate :title, to: :owner\n  def self.build\n  end\n  def shown?\n  end\nend\n"),
    }, accounts=["id"], syncs=["id"])
    assert {"last_synced_at", "balance", "key", "title", "shown"} <= ruby["Account"].members
    assert "build" not in ruby["Account"].members
    assert ruby["Account"].many == {"syncs": "Sync"}

    php = models(tmp_path / "c", {
        "app/HasLabel.php": "<?php\ntrait HasLabel { public function getLabelAttribute() { return 1; } }\n",
        "app/User.php": (
            "<?php\nclass User extends Model {\n  use HasLabel;\n  public function getFullNameAttribute() { return 1; }\n"
            "  protected function nick(): Attribute { return Attribute::make(); }\n  public function email() { return 1; }\n}\n"),
    }, users=["id"])
    assert php["User"].members == {"label", "full_name", "nick"}  # $user->email is still the column: email() is only a call


def test_two_models_with_one_name_and_different_tables_are_both_left_out(tmp_path):
    assert models(tmp_path, {
        "a/models.py": "class Tag(models.Model):\n    pass\n", "b/models.py": "class Tag(models.Model):\n    pass\n",
    }, a_tag=["id"], b_tag=["id"]) == {}


def test_classes_that_inherit_in_a_loop(tmp_path):
    got = models(tmp_path, {"db.py": "class A(B):\n    __tablename__ = 'a'\nclass B(A):\n    pass\n"}, a=["id"])
    assert got["A"].table == "a"


def test_a_class_without_a_table_is_not_a_model(tmp_path):
    assert models(tmp_path, {"api/models.py": "class Check(models.Model):\n    pass\n"}, other=["id"]) == {}


def test_which_files_are_read(tmp_path):
    keep = ["app/models/user.rb", "app/views/users/show.html.erb", "lib/tasks/demo.rake", "resources/views/a.blade.php", "templates/a.html"]
    skip = ["db/migrate/1_x.rb", "api/migrations/0001_x.py", "tests/test_x.py", "spec/a_spec.rb", "node_modules/a/b.py", "vendor/x/y.php",
            "database/seeders/A.php", "app/user_test.rb", "db/schema.rb", "README.md"]
    for name in keep + skip:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("{{ x }}\n")
    files, unread = code_files(tmp_path)
    assert [f.path for f in files] == sorted(keep) and unread == []


def test_templates_we_cannot_read_are_named(tmp_path):
    (tmp_path / "a.haml").write_text("%p= user.nick\n")
    assert code_files(tmp_path) == ([], ["a.haml"])


def test_only_files_that_hold_models_are_parsed(tmp_path):
    (tmp_path / "api").mkdir()
    (tmp_path / "api/models.py").write_text("class Check(models.Model):\n    pass\n")
    for n in range(50):
        (tmp_path / f"plain{n}.py").write_text(f"class Plain{n}(Other):\n    pass\n")
    files, _ = code_files(tmp_path)
    assert set(find_models(files, schema(api_check=["id"]))) == {"Check"}
    assert [f.path for f in files if "root" in f.__dict__] == ["api/models.py"]
