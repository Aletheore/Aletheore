import os

import pytest

from aletheore.trace_evidence import store


@pytest.mark.skipif(os.name == "nt", reason="symlinks")
def test_trace_store_does_not_write_through_a_symlinked_folder(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (repo / ".aletheore").symlink_to(elsewhere)
    with pytest.raises(OSError, match="link"):
        store._write(repo, {}, [], {})
    assert list(elsewhere.iterdir()) == []
