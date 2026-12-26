"""Which lines use a column, how that is known, and how sure it is."""

import pytest

from aletheore.column_use.link import link_columns
from aletheore.column_use.models import code_files, find_models

TABLES = {"users": ["id", "nick", "email"], "accounts": ["id", "owner_id"], "posts": ["id", "title", "user_id"], "pages": ["id", "title"],
          "api_check": ["id", "enabled", "owner_id"], "api_user": ["id", "email", "nick"], "activities": ["id", "extra"],
          "dynamic_challenge": ["id", "decay"], "challenges": ["id", "value"]}
SCHEMA = {"tables": [{"name": t, "columns": [{"name": c} for c in cols]} for t, cols in TABLES.items()]}

DJANGO = {"api/models.py": (
    "class User(models.Model):\n    email = models.TextField()\n"
    "class Check(models.Model):\n    owner = models.ForeignKey(User, models.CASCADE)\n")}
ALCHEMY = {"db.py": (
    "class User(Base):\n    __tablename__ = 'users'\n"
    "class Challenge(Base):\n    __tablename__ = 'challenges'\n"
    "class DynamicChallenge(Challenge):\n    __tablename__ = 'dynamic_challenge'\n")}
RAILS = {
    "app/models/user.rb": "class User < ApplicationRecord\n  has_many :posts\nend\n",
    "app/models/account.rb": "class Account < ApplicationRecord\n  belongs_to :owner, class_name: 'User'\nend\n",
    "app/models/post.rb": "class Post < ApplicationRecord\n  belongs_to :user\nend\n",
    "app/models/page.rb": "class Page < ApplicationRecord\nend\n"}
LARAVEL = {
    "app/Activity.php": "<?php\nclass Activity extends Model {}\n",
    "app/User.php": "<?php\nclass User extends Model { public function posts() { return $this->hasMany(Post::class); } }\n",
    "app/Post.php": "<?php\nclass Post extends Model {}\n"}


def uses(repo, files, *wanted):
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    found, _ = code_files(repo)
    return link_columns(found, find_models(found, SCHEMA), {tuple(w.split(".")) for w in wanted})


def links(repo, base, name, code, wanted):
    return [(u.link, u.certainty) for u in uses(repo, {**base, name: code}, wanted) if u.file == name]


QUERY, OBJECT, RELATION, NAME = ("query", "used"), ("object", "used"), ("relation", "used"), ("name", "possible")


@pytest.mark.parametrize(("code", "wanted", "expected"), [
    ("Check.objects.filter(enabled=True)", "api_check.enabled", QUERY),
    ("Check.objects.filter(owner__email__icontains=x)", "api_user.email", QUERY),
    ("Check.objects.filter(owner=x)", "api_check.owner_id", QUERY),
    ("Check.objects.order_by('-enabled')", "api_check.enabled", QUERY),
    ("Check.objects.filter(Q(enabled=True) | Q(id=1))", "api_check.enabled", QUERY),
    ("Check(enabled=True)", "api_check.enabled", QUERY),
    ("c = Check.objects.get(id=1)\nprint(c.enabled)", "api_check.enabled", OBJECT),
    ("for c in Check.objects.all():\n    c.enabled = False", "api_check.enabled", OBJECT),
    ("names = [c.enabled for c in Check.objects.all()]", "api_check.enabled", OBJECT),
    ("def f(c: Check):\n    return c.enabled", "api_check.enabled", OBJECT),
    ("def f(c: 'Check | None'):\n    return c.enabled", "api_check.enabled", OBJECT),
    ("class V:\n    def a(self):\n        self.c = Check.objects.get(id=1)\n    def b(self):\n        return self.c.enabled", "api_check.enabled", OBJECT),
    ("c = Check.objects.get(id=1)\nprint(c.owner.email)", "api_user.email", RELATION),
    ("def f(check):\n    return check.enabled", "api_check.enabled", NAME),
    ("def f(request):\n    return request.user.nick", "api_user.nick", NAME),
])
def test_django(tmp_path, code, wanted, expected):
    assert links(tmp_path, DJANGO, "api/views.py", code, wanted) == [expected]


@pytest.mark.parametrize(("code", "wanted", "expected"), [
    ("session.query(User).filter(User.nick == x)", "users.nick", QUERY),
    ("db.session.query(User).filter_by(nick=x)", "users.nick", QUERY),
    ("select(User).where(User.nick == x)", "users.nick", QUERY),
    ("User(nick=x)", "users.nick", QUERY),
    ("u = User.query.filter_by(id=1).first()\nprint(u.nick)", "users.nick", OBJECT),
    ("c = DynamicChallenge.query.first()\nprint(c.value)", "challenges.value", OBJECT),
])
def test_sqlalchemy(tmp_path, code, wanted, expected):
    assert links(tmp_path, ALCHEMY, "views.py", code, wanted) == [expected]


@pytest.mark.parametrize(("code", "wanted", "expected"), [
    ("User.where(:nick => x)", "users.nick", QUERY),
    ("User.where(id: 1).order(:nick)", "users.nick", QUERY),
    ("User.order('users.nick desc')", "users.nick", QUERY),
    ("User.where('nick = ?', x)", "users.nick", QUERY),
    ("Post.joins(:user).where(users: { nick: x })", "users.nick", QUERY),
    ("Post.where(user: x)", "posts.user_id", QUERY),
    ("User.maximum('nick')", "users.nick", QUERY),
    ("u = User.find(1)\nputs u.nick", "users.nick", OBJECT),
    ("User.all.each do |u|\n  puts u.nick\nend", "users.nick", OBJECT),
    ("a = Account.find(1)\nputs a.owner.nick", "users.nick", RELATION),
    ("def f(user)\n  user.nick\nend", "users.nick", NAME),
    ("puts @user.nick", "users.nick", NAME),
])
def test_rails(tmp_path, code, wanted, expected):
    assert links(tmp_path, RAILS, "lib/x.rb", code, wanted) == [expected]


@pytest.mark.parametrize(("code", "wanted", "expected"), [
    ("Activity::query()->where('extra', $x);", "activities.extra", QUERY),
    ("Activity::where('id', 1)->where(function ($q) { $q->where('extra', 1); });", "activities.extra", QUERY),
    ("Activity::create(['extra' => 1]);", "activities.extra", QUERY),
    ("$u = User::findOrFail(1); echo $u->nick;", "users.nick", OBJECT),
    ("function f(User $u) { return $u->nick; }", "users.nick", OBJECT),
    ("function f(?User $u) { return $u->nick; }", "users.nick", OBJECT),
    ("foreach (User::all() as $u) { echo $u->nick; }", "users.nick", OBJECT),
    ("User::all()->map(fn ($u) => $u->nick);", "users.nick", OBJECT),
    ("DB::table('x')->where('users.nick', 1);", "users.nick", QUERY),
    ("function f($user) { return $user->nick; }", "users.nick", NAME),
])
def test_laravel(tmp_path, code, wanted, expected):
    assert links(tmp_path, LARAVEL, "app/x.php", "<?php\n" + code, wanted) == [expected]


@pytest.mark.parametrize(("base", "name", "code"), [
    (RAILS, "app/views/a.html.erb", "<p>\n<%= user.nick %></p>"),
    (LARAVEL, "resources/views/a.blade.php", "<p>\n{{ $user->nick }}</p>"),
    (ALCHEMY, "templates/a.html", "<p>\n{{ user.nick }}</p>"),
])
def test_templates(tmp_path, base, name, code):
    got = [u for u in uses(tmp_path, {**base, name: code}, "users.nick") if u.file == name]
    assert [(u.line, u.link, u.certainty) for u in got] == [(2, "name", "possible")]


def test_a_model_reading_its_own_column(tmp_path):
    got = uses(tmp_path, {**RAILS, "app/models/user.rb":
               "class User < ApplicationRecord\n  scope :named, -> { where.not(nick: nil) }\n  def a\n    self.nick\n  end\n  def b\n    nick.upcase\n  end\nend\n"},
               "users.nick")
    assert [(u.line, u.link, u.certainty) for u in got] == [(2, "query", "used"), (4, "object", "used"), (7, "object", "used")]


@pytest.mark.parametrize("model", [
    "class User < ApplicationRecord\n  def nick\n    1\n  end\n  def a\n    self.nick\n  end\nend\n",
    "class User < ApplicationRecord\n  include Named\n  def a\n    self.nick\n  end\nend\n",
    "class User < ApplicationRecord\n  attr_accessor :nick\n  def a\n    self.nick\n  end\nend\n",
], ids=["method", "mixin", "accessor"])
def test_a_member_with_the_columns_name_is_only_possible(tmp_path, model):
    got = uses(tmp_path, {"app/models/user.rb": model, "app/models/concerns/named.rb": "module Named\n  def nick\n  end\nend\n"}, "users.nick")
    assert [(u.link, u.certainty) for u in got] == [("object", "possible")]


def test_a_python_property_and_a_php_accessor_are_only_possible(tmp_path):
    python = ("class User(Base):\n    __tablename__ = 'users'\n    @property\n    def nick(self):\n        return 1\n"
              "    def a(self):\n        return self.nick\n")
    assert [(u.link, u.certainty) for u in uses(tmp_path / "a", {"db.py": python}, "users.nick")] == [("object", "possible")]
    php = "<?php\nclass User extends Model {\n function getNickAttribute() { return 1; }\n function a() { return $this->nick; }\n}\n"
    assert [(u.link, u.certainty) for u in uses(tmp_path / "b", {"app/User.php": php}, "users.nick")] == [("object", "possible")]


@pytest.mark.parametrize(("name", "code", "wanted"), [
    ("app/models/user.rb", "class User < ApplicationRecord\n  def a\n    nick = 1\n    if nick\n      nick\n    end\n  end\nend\n", "users.nick"),
    ("app/models/user.rb", "class User < ApplicationRecord\n  def a(nick)\n    nick\n  end\nend\n", "users.nick"),
    ("lib/x.rb", "p = Page.find(1)\nputs p.title", "posts.title"),
    ("lib/x.rb", "config.nick", "users.nick"),
    ("lib/x.rb", "def f(user)\n  user[:nick]\nend", "users.nick"),
    ("lib/x.rb", "x = 'nick'\ny = data['nick']\nputs({ nick: 1 })", "users.nick"),
    ("lib/x.rb", "user = { nick: 1 }\nputs user.nick", "users.nick"),
    ("lib/x.rb", "# user.nick\nputs 'user.nick'", "users.nick"),
    ("lib/x.rb", "User.where('nickname = ?', x)", "users.nick"),
])
def test_what_is_not_a_use(tmp_path, name, code, wanted):
    assert uses(tmp_path, {**RAILS, name: code}, wanted) == []


def test_one_row_per_line_and_the_surer_one_wins(tmp_path):
    got = uses(tmp_path, {**RAILS, "lib/x.rb": "def f(user)\n  User.where(nick: user.nick)\nend"}, "users.nick")
    assert [(u.table, u.column, u.file, u.line, u.text, u.link, u.certainty) for u in got] == [
        ("users", "nick", "lib/x.rb", 2, "User.where(nick: user.nick)", "query", "used")]


def test_files_that_cannot_be_followed_do_not_stop_the_rest(tmp_path):
    deep = "x = " + "(" * 3000 + "1" + ")" * 3000 + "  # nick\n"
    got = uses(tmp_path, {**ALCHEMY, "deep.py": deep, "views.py": "User(nick=x)"}, "users.nick")
    assert [u.file for u in got] == ["views.py"]


@pytest.mark.parametrize("line", [
    "after_create { log(nick) }", "before_save do\n    self.nick = 1\n  end", "validates :email, if: -> { nick }"])
def test_callbacks_run_on_the_object(tmp_path, line):
    got = uses(tmp_path, {**RAILS, "app/models/user.rb": f"class User < ApplicationRecord\n  {line}\nend\n"}, "users.nick")
    assert [(u.link, u.certainty) for u in got] == [OBJECT]


@pytest.mark.parametrize(("base", "name", "code", "wanted", "expected"), [
    (ALCHEMY, "x.py", "Column(Integer, ForeignKey('users.id'))", "users.id", [QUERY]),
    (LARAVEL, "app/x.php", "<?php\nUser::query()->join('posts', function ($j) { $j->on('posts.user_id', '=', 'users.id'); });", "users.id", [QUERY]),
    (LARAVEL, "app/x.php", "<?php\n$q->select(['users.nick as n']);", "users.nick", [QUERY]),
    (LARAVEL, "app/x.php", "<?php\n$sort = 'users.nick';", "users.nick", [NAME]),
    (LARAVEL, "app/x.php", "<?php\necho __('users.nick');", "users.nick", []),
    (LARAVEL, "app/x.php", "<?php\nUser::with('posts:id,title')->get();", "posts.title", [QUERY]),
    (RAILS, "lib/x.rb", "puts t('users.nick')", "users.nick", []),
])
def test_columns_named_with_their_table(tmp_path, base, name, code, wanted, expected):
    assert links(tmp_path, base, name, code, wanted) == expected


def test_a_typed_field_keeps_its_type_when_it_is_also_assigned(tmp_path):
    code = "class A { private User $u; function f() { $this->u = $this->find(); } function g() { return $this->u->nick; } }"
    assert links(tmp_path, LARAVEL, "app/A.php", "<?php\n" + code, "users.nick") == [OBJECT]


def test_every_column_list_of_an_upsert(tmp_path):
    assert links(tmp_path, LARAVEL, "app/x.php", "<?php\nUser::query()->upsert($rows, ['email'], ['id', 'nick']);", "users.nick") == [QUERY]


def test_a_backref_to_one_row(tmp_path):
    base = {"db.py": ("class User(Base):\n    __tablename__ = 'users'\n"
                      "class Page(Base):\n    __tablename__ = 'pages'\n    owner_id = Column(Integer)\n    owner = relationship('User', backref=backref('page', uselist=False))\n")}
    assert links(tmp_path, base, "x.py", "u = User.query.first()\nprint(u.page.title)", "pages.title") == [RELATION]
