"""`aletheore query column-use TABLE.COLUMN` and the MCP tool list every use of a column."""

import pytest
from typer.testing import CliRunner

from aletheore.cli import app
from aletheore.column_use import ColumnUseError, column_use
from aletheore.mcp_server import build_server

FILES = {
    "db/migrate/20240101000000_create_users.rb": (
        "class CreateUsers < ActiveRecord::Migration[7.0]\n  def change\n    create_table :users do |t|\n      t.string :email\n"
        "      t.string :nick\n    end\n  end\nend\n"),
    "app/models/user.rb": "class User < ApplicationRecord\nend\n",
    "app/a.rb": "User.where(email: 'x')\n",
    "app/b.rb": "def f(user)\n  user.email\nend\n" + "def g(user)\n  user.email\nend\n" * 9,
}


@pytest.fixture
def repo(tmp_path):
    for name, text in FILES.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    return tmp_path


def _query(repo, *args):
    return CliRunner().invoke(app, ["query", "column-use", *args, "--path", str(repo)])


def test_every_use_is_listed(repo):
    result = column_use(repo, "users.email")
    assert (result["table"], result["column"]) == ("users", "email")
    assert result["used"] == [{"file": "app/a.rb", "line": 1, "text": "User.where(email: 'x')", "link": "query", "certainty": "used"}]
    assert len(result["possible"]) == 10
    assert any("tests" in line for line in result["limits"])


def test_a_column_nothing_uses(repo):
    result = column_use(repo, "users.nick")
    assert result["used"] == [] and result["possible"] == []


@pytest.mark.parametrize(("target", "message"), [
    ("users", "TABLE.COLUMN"), ("user.email", "users.email"), ("users.emial", "users.email"), ("zzz.qqq", "no table named zzz")])
def test_a_wrong_target_names_the_closest(repo, target, message):
    with pytest.raises(ColumnUseError, match=message.replace(".", r"\.")):
        column_use(repo, target)
    done = _query(repo, target)
    assert done.exit_code == 1 and message in done.output


def test_a_repository_with_no_migrations(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    with pytest.raises(ColumnUseError, match="no database tables could be read"):
        column_use(tmp_path, "users.email")


def test_the_command(repo):
    done = _query(repo, "users.email")
    assert done.exit_code == 0 and "app/a.rb" in done.output and "app/b.rb" in done.output
    missing = _query(repo)
    assert missing.exit_code == 1 and "TABLE.COLUMN" in missing.output


@pytest.mark.asyncio
async def test_the_mcp_tool(repo):
    server = build_server(repo)
    text = (await server.call_tool("aletheore_column_use", {"column": "users.email"})).content[0].text
    assert "app/a.rb" in text and "app/b.rb" in text
    wrong = await server.call_tool("aletheore_column_use", {"column": "users.emial"})
    assert wrong.is_error and "users.email" in wrong.content[0].text


@pytest.mark.asyncio
async def test_a_long_mcp_answer_is_cut_and_can_be_paged(repo):
    (repo / "app/c.rb").write_text("".join(f"User.where(email: 'someone-with-a-long-address-{i}@example.com')\n" for i in range(1500)))
    server = build_server(repo)
    text = (await server.call_tool("aletheore_column_use", {"column": "users.email"})).content[0].text
    assert "address-0@" in text and "address-1499@" not in text and "aletheore_page" in text
    page = await server.call_tool("aletheore_page", {"tool": "aletheore_column_use", "target": "users.email", "section": "used", "offset": 1490})
    assert "address-1499@" in page.content[0].text
    wrong = await server.call_tool("aletheore_page", {"tool": "aletheore_column_use", "target": "users.emial", "section": "used"})
    assert wrong.is_error and "users.email" in wrong.content[0].text
