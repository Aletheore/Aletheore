"""Limits and checks on repository-controlled input to exact edges (from the safety audit)."""
import os

import pytest

from aletheore.scip import provision, reader
from aletheore.scip.convert import convert_index
from aletheore.scip.reader import ScipError, read_index_bytes
from aletheore.scip.run import java_sources
from aletheore.scip.validate import validate_documents
from tests.scip_fixture import doc, encode_index, occ


def _repo(tmp_path, *names):
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    for n in names:
        (repo / n).write_text("a = 1\n")
    return repo


def test_an_index_with_too_many_occurrences_is_refused_while_decoding(monkeypatch):
    monkeypatch.setattr(reader, "MAX_OCCURRENCES", 3)
    data = encode_index(tool="t", version="1", documents=[doc("a.py", [occ(0, 0, 1, "s.", 0) for _ in range(5)])])
    with pytest.raises(ScipError, match="too many occurrences"):
        read_index_bytes(data)


def test_an_index_with_too_many_documents_is_refused(monkeypatch):
    monkeypatch.setattr(reader, "MAX_DOCUMENTS", 2)
    data = encode_index(tool="t", version="1", documents=[doc(f"{i}.py", []) for i in range(3)])
    with pytest.raises(ScipError, match="too many documents"):
        read_index_bytes(data)


def test_a_document_listed_twice_is_checked_once(tmp_path):
    repo = _repo(tmp_path, "a.py")
    index = read_index_bytes(encode_index(tool="t", version="1", documents=[doc("a.py", []), doc("a.py", [])]))
    accepted, rejected, _ = validate_documents(index, repo, 0.0)
    assert accepted == {"a.py"} and [r.reason for r in rejected] == ["listed more than once"]


def test_a_nul_in_a_document_path_rejects_that_document_only(tmp_path):
    repo = _repo(tmp_path, "a.py")
    index = read_index_bytes(encode_index(tool="t", version="1", documents=[doc("bad\x00.py", []), doc("a.py", [])]))
    accepted, rejected, _ = validate_documents(index, repo, 0.0)
    assert accepted == {"a.py"} and len(rejected) == 1


def test_conversion_stops_at_its_time_budget(tmp_path):
    repo = _repo(tmp_path, "a.py")
    index = read_index_bytes(encode_index(tool="t", version="1", documents=[doc("a.py", [occ(0, 0, 1, "s.", 0)])]))
    with pytest.raises(ScipError, match="time budget"):
        convert_index(index, repo, {"a.py"}, budget=-1)


@pytest.mark.skipif(os.name == "nt", reason="symlinks")
def test_java_sources_skip_symlinks_and_odd_names(tmp_path):
    repo = tmp_path / "repo"
    (repo / "src" / "main" / "java").mkdir(parents=True)
    good = repo / "src" / "main" / "java" / "A.java"
    good.write_text("class A {}")
    outside = tmp_path / "Secret.java"
    outside.write_text("class Secret {}")
    (repo / "src" / "main" / "java" / "L.java").symlink_to(outside)
    (repo / "src" / "main" / "java" / "B\nC.java").write_text("class B {}")
    assert java_sources(repo) == [good]


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_a_cache_folder_others_can_write_is_refused(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setenv("ALETHEORE_INDEXER_DIR", str(cache))
    os.chmod(cache, 0o777)
    with pytest.raises(provision.ProvisionError, match="not private"):
        provision.ensure("scip-go", fetch=lambda *a, **k: None, run=lambda *a, **k: None)
    os.chmod(cache, 0o700)


def test_a_cached_tool_that_no_longer_matches_its_recorded_hash_is_not_run(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    monkeypatch.setenv("ALETHEORE_INDEXER_DIR", str(cache))
    monkeypatch.setenv("ALETHEORE_NO_INDEXER_DOWNLOAD", "1")
    tool = provision.TOOLS["scip-go"]
    entry = provision._entry(tool)
    entry.parent.mkdir(parents=True)
    os.chmod(cache, 0o700)
    entry.write_bytes(b"real")
    (entry.parent / f"{tool.name}.sha256").write_text(provision._digest(entry, "0" * 64))
    assert provision.ensure("scip-go") == str(entry)
    entry.write_bytes(b"tampered")
    with pytest.raises(provision.ProvisionError):
        provision.ensure("scip-go")
