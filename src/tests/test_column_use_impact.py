"""`aletheore impact --diff --check-columns` names the dropped columns that code still uses."""

import subprocess

import pytest
from typer.testing import CliRunner

import aletheore.column_use as column_use
from aletheore.change_impact import change_impact
from aletheore.cli import _print_impact, app
from aletheore.diff_symbols import git_changes

EVIDENCE = {"repository": {"modules": []}}  # columns are read from the files, not from the scan
BASE = {
    "db/migrate/20240101000000_create_users.rb": (
        "class CreateUsers < ActiveRecord::Migration[7.0]\n  def change\n    create_table :users do |t|\n"
        "      t.string :username\n      t.boolean :mailing_list_enabled\n      t.boolean :legacy\n    end\n  end\nend\n"),
    "app/models/user.rb": "class User < ApplicationRecord\nend\n",
    "app/email_parser.rb": "class EmailParser\n  def user\n    @u ||= User.find_by(username: 'x')\n    User.where(mailing_list_enabled: true).first\n  end\nend\n",
    "app/views/x.html.erb": "<%= user.legacy %>\n",
    "app/views/y.html.haml": "= user.legacy\n",
}
RENAME = "class R < ActiveRecord::Migration[7.0]\n  def change\n    rename_column :users, :mailing_list_enabled, :mailing_list_mode\n  end\nend\n"
DROP = "class D < ActiveRecord::Migration[7.0]\n  def change\n    remove_column :users, :legacy, :boolean\n  end\nend\n"


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args], capture_output=True, check=True)


@pytest.fixture
def repo(tmp_path):
    for name, text in BASE.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "one")
    return tmp_path


@pytest.fixture
def impact(repo):
    def run(files, base=None):
        for name, text in files.items():
            (repo / name).write_text(text)
        return change_impact(EVIDENCE, repo, changes=git_changes(repo, base), base_ref=base, check_columns=True)
    return run


def test_a_renamed_column_that_code_still_uses(impact, capsys):
    result = impact({"db/migrate/20240202000000_rename.rb": RENAME})
    (row,) = result["dropped_columns"]
    assert (row["table"], row["column"], row["renamed_to"]) == ("users", "mailing_list_enabled", "mailing_list_mode")
    assert (row["file"], row["line"]) == ("db/migrate/20240202000000_rename.rb", 3)
    assert [(u["file"], u["line"], u["link"]) for u in row["used"]] == [("app/email_parser.rb", 4, "query")]
    assert row["possible"] == [] and row["possible_total"] == 0
    assert result["risk"]["level"] == "high"
    assert any(r["kind"] == "severity" and r["tier"] == "high" and "users.mailing_list_enabled" in r["text"] for r in result["risk"]["reasons"])
    _print_impact(result)
    out = capsys.readouterr().out
    assert "dropped or renamed columns still used in code (1):" in out
    assert "users.mailing_list_enabled, now mailing_list_mode" in out and "app/email_parser.rb:4" in out


def test_only_possible_uses_leave_the_risk_alone(impact, capsys):
    result = impact({"db/migrate/20240202000000_drop.rb": DROP})
    (row,) = result["dropped_columns"]
    assert row["used"] == [] and row["possible_total"] == 1 and row["possible"][0]["file"] == "app/views/x.html.erb"
    assert result["risk"]["level"] == "low"
    assert any(".haml" in line for line in result["limits"])
    assert any("tests" in line and "vendored" in line for line in result["limits"])
    _print_impact(result)
    out = capsys.readouterr().out
    assert "still used in code" not in out
    assert "dropped or renamed columns possibly used in code (1):" in out


def test_possible_uses_are_counted_in_full_and_five_are_listed(impact):
    result = impact({"db/migrate/20240202000000_drop.rb": DROP, "app/views/x.html.erb": "<%= user.legacy %>\n" * 8})
    (row,) = result["dropped_columns"]
    assert len(row["possible"]) == 5 and row["possible_total"] == 8


def test_a_dropped_column_nothing_uses(impact, capsys):
    result = impact({"db/migrate/20240202000000_drop.rb": DROP, "app/views/x.html.erb": "<p>\n"})
    (row,) = result["dropped_columns"]
    assert row["used"] == [] and row["possible"] == []
    _print_impact(result)
    assert "dropped or renamed columns" not in capsys.readouterr().out


def test_no_migration_means_no_work(impact, monkeypatch, capsys):
    monkeypatch.setattr(column_use, "extract_schema", lambda *a: pytest.fail("read the schema"))
    monkeypatch.setattr(column_use, "code_files", lambda *a: pytest.fail("read the code"))
    result = impact({"app/email_parser.rb": "class EmailParser\nend\n"})
    assert result["dropped_columns"] == [] and not any("column" in line for line in result["limits"])
    _print_impact(result)
    assert "column" not in capsys.readouterr().out


def test_an_error_in_the_column_check_does_not_stop_impact(impact, monkeypatch):
    def fail(*args):
        raise ValueError("boom")
    monkeypatch.setattr(column_use, "extract_schema", fail)
    result = impact({"db/migrate/20240202000000_drop.rb": DROP})
    assert result["dropped_columns"] == [] and result["risk"]["level"]
    assert [line for line in result["limits"] if "dropped columns were not checked" in line and "boom" in line]


def test_with_a_base_uncommitted_edits_are_named(repo, impact):
    _git(repo, "checkout", "-q", "-b", "work")
    (repo / "db/migrate/20240202000000_drop.rb").write_text(DROP)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "two")
    assert not any("uncommitted" in line for line in impact({}, base="main")["limits"])
    result = impact({"app/email_parser.rb": "class EmailParser\nend\n"}, base="main")
    assert len(result["dropped_columns"]) == 1
    assert sum("uncommitted" in line for line in result["limits"]) == 1


def test_targets_do_not_look_for_columns(repo):
    evidence = {"repository": {"modules": [{"path": "app/email_parser.rb", "symbols": {"functions": [], "classes": []}}]}}
    assert change_impact(evidence, repo, targets=["app/email_parser.rb"], check_columns=True)["dropped_columns"] == []


def test_columns_are_checked_only_when_asked_for(repo, monkeypatch):
    (repo / "db/migrate/20240202000000_rename.rb").write_text(RENAME)
    monkeypatch.setattr(column_use, "extract_schema", lambda *a: pytest.fail("read the schema"))
    result = change_impact(EVIDENCE, repo, changes=git_changes(repo, None))
    assert result["dropped_columns"] is None and result["risk"]["level"] == "low"
    _print_impact(result)


def test_the_command_checks_columns_when_asked(repo, monkeypatch):
    monkeypatch.setattr("aletheore.cli._load_evidence_or_exit", lambda repo: EVIDENCE)
    monkeypatch.setattr("aletheore.code_graph.source.evidence_on_index", lambda evidence, *a, **k: evidence)
    (repo / "db/migrate/20240202000000_rename.rb").write_text(RENAME)
    run = lambda *args: CliRunner().invoke(app, ["impact", "--path", str(repo), *args])
    assert "mailing_list_mode" not in run("--diff").output
    assert "users.mailing_list_enabled, now mailing_list_mode" in run("--diff", "--check-columns").output
    wrong = run("app/email_parser.rb", "--check-columns")
    assert wrong.exit_code == 1 and "--check-columns only applies with --diff" in wrong.output


def test_the_command(repo):
    assert CliRunner().invoke(app, ["scan", str(repo)]).exit_code == 0
    (repo / "db/migrate/20240202000000_rename.rb").write_text(RENAME)
    result = CliRunner().invoke(app, ["impact", "--path", str(repo), "--diff", "--check-columns"])
    assert result.exit_code == 0 and "users.mailing_list_enabled" in result.output
