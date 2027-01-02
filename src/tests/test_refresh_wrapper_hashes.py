import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
TABLE = Path("src/aletheore/static_analysis/wrapper_hashes.py")
GRADLE = "https://gradle.org/release-checksums/"
APACHE = "https://repo.maven.apache.org/maven2/org/apache/maven/wrapper/maven-wrapper"
TAKARI = "https://repo.maven.apache.org/maven2/io/takari/maven-wrapper"
METADATA = f"{APACHE}/maven-metadata.xml"
SHA1 = f"{APACHE}/1/maven-wrapper-1.jar.sha1"


@pytest.fixture
def refresh(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("refresh_wrapper_hashes", ROOT / "scripts/refresh_wrapper_hashes.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    responses = {GRADLE: "\n".join(f"Wrapper JAR {i:064x}" for i in range(50))}
    for offset, base in enumerate((APACHE, TAKARI)):
        responses[f"{base}/maven-metadata.xml"] = "".join(f"<version>{i}</version>" for i in range(1, 12))
        for i in range(1, 12):
            responses[f"{base}/{i}/maven-wrapper-{i}.jar.sha1"] = f"{offset * 11 + i:040x}\n"
    monkeypatch.setattr(script, "_get", responses.__getitem__)
    monkeypatch.setattr(script, "TARGET", tmp_path / "wrapper_hashes.py")
    return script, responses


def test_unchanged_hashes_preserve_old_date(refresh, capsys):
    script, _ = refresh
    assert script.main() == 0
    generated = f"Generated {script.datetime.date.today().isoformat()}".encode()
    old = script.TARGET.read_bytes().replace(generated, b"Generated 2000-01-01", 1)
    script.TARGET.write_bytes(old)
    capsys.readouterr()

    assert script.main() == 0
    assert script.TARGET.read_bytes() == old
    assert "hashes are current" in capsys.readouterr().out


def test_new_hash_is_added(refresh):
    script, responses = refresh
    assert script.main() == 0
    old_hash = responses[SHA1].strip()
    new_hash = "a" * 40
    responses[METADATA] += "<version>12</version>"
    responses[f"{APACHE}/12/maven-wrapper-12.jar.sha1"] = new_hash

    assert script.main() == 0
    table = script.TARGET.read_text(encoding="utf-8")
    assert f'"{new_hash}"' in table and f'"{old_hash}"' in table


@pytest.mark.skipif(
    sys.platform == "win32" or not shutil.which("bash") or not shutil.which("git"),
    reason="requires bash and Git on a non-Windows platform",
)
def test_same_day_workflow_runs_each_push_and_open_a_pr(tmp_path):
    workflow = yaml.safe_load((ROOT / ".github/workflows/refresh-wrapper-hashes.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["refresh"]["steps"]
    run = next(step["run"] for step in steps if step["name"] == "Open a pull request if the table changed")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("date", "echo 20270101"), ("gh", 'echo "$1 $2 $(git branch --show-current)" >> "$TEST_GH_LOG"')):
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (bin_dir / name).chmod(0o755)

    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_") and key != "BASH_ENV"}
    env.update(
        PATH=os.pathsep.join((str(bin_dir), env.get("PATH", os.defpath))),
        TEST_GH_LOG=str(tmp_path / "gh.log"),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_AUTHOR_NAME="Wrapper Hash Test",
        GIT_AUTHOR_EMAIL="test@example.invalid",
        GIT_COMMITTER_NAME="Wrapper Hash Test",
        GIT_COMMITTER_EMAIL="test@example.invalid",
    )

    def command(*args, cwd=tmp_path):
        result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, f"{args[0]} failed:\n{result.stdout}\n{result.stderr}"
        return result.stdout.strip()

    remote = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    command("git", "init", "--bare", str(remote))
    command("git", "symbolic-ref", "HEAD", "refs/heads/main", cwd=remote)
    command("git", "clone", str(remote), str(seed))
    (seed / TABLE).parent.mkdir(parents=True)
    (seed / TABLE).write_text("old table\n", encoding="utf-8")
    command("git", "add", str(TABLE), cwd=seed)
    command("git", "commit", "-m", "seed table", cwd=seed)
    command("git", "push", "origin", "HEAD:main", cwd=seed)

    for run_id, attempt in (("7", "1"), ("7", "2"), ("8", "1")):
        env.update(GITHUB_RUN_ID=run_id, GITHUB_RUN_ATTEMPT=attempt)
        clone = tmp_path / f"clone-{run_id}-{attempt}"
        command("git", "clone", str(remote), str(clone))
        (clone / TABLE).write_text(f"table {run_id}-{attempt}\n", encoding="utf-8")
        command("bash", "-e", "-o", "pipefail", "-c", run, cwd=clone)
        *_, last = (tmp_path / "gh.log").read_text(encoding="utf-8").splitlines()
        assert last.startswith("pr create chore/refresh-wrapper-hashes-20270101")
        branch = last.rsplit(" ", 1)[1]
        assert command("git", "show", f"refs/heads/{branch}:{TABLE}", cwd=remote) == f"table {run_id}-{attempt}"

    branches = command("git", "for-each-ref", "--format=%(refname)", "refs/heads/chore", cwd=remote).splitlines()
    assert len(branches) == 3
    assert len((tmp_path / "gh.log").read_text(encoding="utf-8").splitlines()) == 3


def test_failed_maven_fetch_refuses_to_overwrite_table(refresh, capsys):
    script, responses = refresh
    assert script.main() == 0
    original = script.TARGET.read_text(encoding="utf-8")

    responses[SHA1] = None
    assert script.main() == 1
    assert script.TARGET.read_text(encoding="utf-8") == original
    assert "failed" in capsys.readouterr().err

    responses[METADATA] = None
    assert script.main() == 1
    assert script.TARGET.read_text(encoding="utf-8") == original
