from pathlib import Path
from unittest.mock import patch

import pytest

from aletheore.council import bundle_transport as bt


def test_import_bundle_checks_size_before_read_bytes(tmp_path):
    bundle = tmp_path / "big.bundle"
    bundle.write_bytes(b"x")
    with patch.object(bt, "MAX_BUNDLE_BYTES", 0), patch.object(
        Path, "read_bytes", side_effect=AssertionError("read_bytes must not be called")
    ):
        with pytest.raises(bt.TransportError, match="over the size limit"):
            bt.import_bundle(tmp_path, "alice", "council/room1/worker1", bundle, "0" * 64)


def test_create_bundle_checks_size_before_read_bytes(tmp_path):
    out = tmp_path / "out.bundle"

    def fake_git(repo, *args, **kwargs):
        class Res:
            stdout = "1\n" if "rev-list" in args else ("a" * 40 + "\n")
            returncode = 0

        if args[:2] == ("bundle", "create"):
            out.write_bytes(b"x")
        return Res()

    with patch.object(bt, "_git", side_effect=fake_git), patch.object(
        bt, "MAX_BUNDLE_BYTES", 0
    ), patch.object(
        Path, "read_bytes", side_effect=AssertionError("read_bytes must not be called")
    ):
        with pytest.raises(bt.TransportError, match="over the 0 byte limit"):
            bt.create_bundle(tmp_path, "council/room1/worker1", "a" * 40, out)
    assert not out.exists()


def test_import_bundle_rejects_malformed_list_heads_line(tmp_path):
    import hashlib
    from types import SimpleNamespace
    from unittest.mock import patch

    bundle = tmp_path / "b.bundle"
    bundle.write_bytes(b"data")
    sha = hashlib.sha256(b"data").hexdigest()

    def fake_git(cwd, *args, check=True):
        if args[:2] == ("bundle", "list-heads"):
            return SimpleNamespace(returncode=0, stdout="malformed-line-no-space\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with patch.object(bt, "_git", side_effect=fake_git):
        with pytest.raises(bt.TransportError, match="expected branch"):
            bt.import_bundle(tmp_path, "bob", "council/room1/worker1", bundle, sha)


def test_check_new_commits_blocks_case_and_trailing_dot_variants(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import patch

    for bad_name in (".GITATTRIBUTES", "sub/.Gitmodules", ".gitattributes."):
        raw = f":000000 100644 {'0' * 40} {'1' * 40} A\0{bad_name}\0"
        with patch.object(bt, "_git", return_value=SimpleNamespace(returncode=0, stdout=raw, stderr="")):
            with pytest.raises(bt.TransportError, match="not allowed"):
                bt._check_new_commits(tmp_path, "refs/heads/b")
