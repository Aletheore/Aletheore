"""Ruby: model macros, configuration blocks and jbuilder templates."""
from __future__ import annotations

from aletheore.function_facts import datamodel
from aletheore.function_facts.spec import spec_for


def _types(rel: str, source: str):
    return datamodel.extract_types(rel, source.encode(), spec_for(rel))


MODEL = """class User < ActiveRecord::Base
  devise :database_authenticatable, :validatable
  has_many :articles, dependent: :destroy
  validates :username, uniqueness: { case_sensitive: true }, presence: true
  enum status: { draft: 0, live: 1 }
  attr_accessor :token
  MAX = 5
end
"""


def test_model_macros_become_fields_with_their_options():
    (t,) = _types("app/models/user.rb", MODEL)
    by = {f.name: f for f in t.fields}
    assert t.name == "User" and t.bases == ("ActiveRecord::Base",)
    assert "uniqueness: { case_sensitive: true }" in by["username"].constraints and "presence: true" in by["username"].constraints
    assert by["articles"].constraints[0] == "has_many" and "dependent: :destroy" in by["articles"].constraints
    assert by["status"].default.startswith("{ draft: 0")
    assert by["token"].constraints == ("attr_accessor",)
    assert by["MAX"].default == "5"
    assert any(a.startswith("devise :database_authenticatable") for a in t.annotations)
    assert any("has_many" in r for r in t.relations)


def test_configuration_block_literals_are_recorded_by_path():
    src = "Devise.setup do |config|\n  config.password_length = 6..128\n  config.case_insensitive_keys = [:email]\n  config.mailer_sender = 'a@b.c'\n  config.secret = Rails.secret\nend\nLIMIT = 10\n"
    values = {t.name: {f.name: f.default for f in t.fields} for t in _types("config/initializers/devise.rb", src)}
    assert values["Devise.setup"] == {"config.password_length": "6..128", "config.case_insensitive_keys": "[:email]", "config.mailer_sender": "'a@b.c'"}
    assert values["constants"] == {"LIMIT": "10"}


def test_jbuilder_template_lists_keys_and_nested_blocks():
    src = "json.(user, :id, :email)\njson.token user.generate_jwt\njson.user do\n  json.id 1\nend\njson.partial! 'x', a: 1\n"
    (t,) = _types("app/views/users/_user.json.jbuilder", src)
    by = {f.name: f.default for f in t.fields}
    assert t.kind == "template" and t.name == "_user.json.jbuilder"
    assert by["extract"] == "user, :id, :email"
    assert by["token"] == "user.generate_jwt"
    assert by["user.id"] == "1"
    assert "partial!" in by
