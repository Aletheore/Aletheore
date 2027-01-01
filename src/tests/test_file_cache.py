from pathlib import Path

import pytest

from aletheore import file_cache
from aletheore.error_handling import map_error_handling
from aletheore.scanner.detect import detect_languages
from aletheore.secrets import _legacy_redact, find_secrets

AWS = "AKIAABCDEFGHIJKLMNOP"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("ALETHEORE_DISABLE_LOCAL_SCAN_CACHE", raising=False)
    monkeypatch.delenv("ALETHEORE_FILE_CACHE_PATH", raising=False)
    file_cache._hash_memo.clear()
    (tmp_path / ".aletheore").mkdir()
    (tmp_path / "a.py").write_text(f'KEY = "{AWS}"\n')
    (tmp_path / "b.py").write_text('class AppError(Exception):\n    pass\n\ndef f():\n    raise AppError()\n')
    (tmp_path / "c.hpp").write_text("class Boom : public std::runtime_error {};\nvoid g() { throw Boom(); }\n")
    return tmp_path


def _count_computes(monkeypatch, module, name):
    calls = []
    real = getattr(module, name)

    def spy(jobs):
        calls.append([rel for _path, rel in jobs])
        return real(jobs)

    monkeypatch.setattr(module, name, spy)
    return calls


def test_unchanged_files_are_reused_and_edited_ones_recomputed(repo, monkeypatch):
    import aletheore.secrets as secrets

    calls = _count_computes(monkeypatch, secrets, "_scan_many_for_secrets")
    first = find_secrets(repo)
    second = find_secrets(repo)
    assert first == second
    assert len(calls) == 1  # second scan was all cache hits

    (repo / "b.py").write_text('TOKEN = "ghp_' + "a" * 36 + '"\n')
    third = find_secrets(repo)
    assert calls[-1] == ["b.py"]
    assert {f["path"] for f in third["findings"]} == {"a.py", "b.py"}


def test_deleted_files_are_dropped_from_the_cache(repo):
    find_secrets(repo)
    (repo / "a.py").unlink()
    assert find_secrets(repo)["findings"] == []
    cache = file_cache.open_cache(repo)
    try:
        rows = list(cache._conn.execute("SELECT path FROM entries WHERE kind = 'secrets'"))
    finally:
        cache.close()
    assert ("a.py",) not in rows


def test_baseline_is_applied_after_the_cache_in_both_formats(repo):
    # Acceptance depends on the baseline, not the file, so a baseline edited
    # after a cached scan must still take effect: current format matches on
    # match_preview, the legacy first4...last4 format by digest.
    finding = find_secrets(repo)["findings"][0]
    assert finding["accepted"] is False

    current = [{"path": "a.py", "pattern": finding["pattern"], "match_preview": finding["match_preview"]}]
    assert find_secrets(repo, baseline=current)["findings"][0]["accepted"] is True

    legacy = [{"path": "a.py", "pattern": finding["pattern"], "match_preview": _legacy_redact(AWS)}]
    assert find_secrets(repo, baseline=legacy)["findings"][0]["accepted"] is True

    other_path = [{**legacy[0], "path": "elsewhere.py"}]
    assert find_secrets(repo, baseline=other_path)["findings"][0]["accepted"] is False
    assert "_legacy_preview_digest" not in find_secrets(repo)["findings"][0]


def test_a_legacy_baseline_entry_accepts_only_its_own_value_on_a_shared_line(repo):
    other = "AKIAZYXWVUTSRQPONMLK"
    (repo / "a.py").write_text(f'KEYS = ["{AWS}", "{other}"]\n')
    findings = find_secrets(repo)["findings"]
    pattern = findings[0]["pattern"]
    legacy = [{"path": "a.py", "pattern": pattern, "match_preview": _legacy_redact(other)}]
    accepted = {f["match_preview"]: f["accepted"] for f in find_secrets(repo, baseline=legacy)["findings"] if f["pattern"] == pattern}
    assert sorted(accepted.values()) == [False, True]


def test_the_cache_file_holds_nothing_derived_from_the_raw_secret(repo):
    # Only the salted match_preview may reach disk. The legacy first4...last4
    # preview (or any unsalted hash of it) is 8 raw characters of the secret,
    # brute-forceable from a hash when the prefix is known (AKIA...).
    import hashlib
    import sqlite3

    find_secrets(repo)
    legacy = _legacy_redact(AWS)
    db = sqlite3.connect(repo / ".aletheore" / "file-cache.db")
    payloads = [row[0] for row in db.execute("SELECT payload FROM entries WHERE kind = 'secrets'")]
    db.close()
    assert payloads and any("match_preview" in p for p in payloads)
    for forbidden in (AWS, AWS[:4], legacy, hashlib.sha256(legacy.encode()).hexdigest(), "_legacy"):
        assert not any(forbidden in p for p in payloads), forbidden


def test_nothing_is_read_or_written_under_the_hosted_opt_out(repo, monkeypatch):
    monkeypatch.setenv("ALETHEORE_DISABLE_LOCAL_SCAN_CACHE", "1")
    find_secrets(repo)
    map_error_handling(repo)
    detect_languages(repo)
    assert not (repo / ".aletheore" / "file-cache.db").exists()


def test_no_cache_file_outside_a_scans_aletheore_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("ALETHEORE_DISABLE_LOCAL_SCAN_CACHE", raising=False)
    (tmp_path / "a.py").write_text(f'KEY = "{AWS}"\n')
    find_secrets(tmp_path)
    assert not (tmp_path / ".aletheore").exists()


def test_a_scanner_change_invalidates_its_entries(repo, monkeypatch):
    import aletheore.secrets as secrets

    calls = _count_computes(monkeypatch, secrets, "_scan_many_for_secrets")
    find_secrets(repo)
    monkeypatch.setattr(file_cache, "code_version", lambda *a, **k: "a-different-build")
    find_secrets(repo)
    assert len(calls) == 2 and len(calls[1]) == 3


def test_cached_and_fresh_results_are_identical_for_every_stage(repo, monkeypatch):
    fresh = (find_secrets(repo), map_error_handling(repo), detect_languages(repo))
    cached = (find_secrets(repo), map_error_handling(repo), detect_languages(repo))
    monkeypatch.setenv("ALETHEORE_DISABLE_LOCAL_SCAN_CACHE", "1")
    uncached = (find_secrets(repo), map_error_handling(repo), detect_languages(repo))
    assert fresh == cached == uncached
    assert {t["name"] for t in fresh[1]["error_types"]} == {"AppError", "Boom"}


def test_explicit_cache_path_works_even_with_the_local_cache_disabled(repo, tmp_path, monkeypatch):
    # A trusted caller (e.g. a worker that owns the file, outside the checkout)
    # can still get caching.
    db = tmp_path / "trusted" / "cache.db"
    monkeypatch.setenv("ALETHEORE_DISABLE_LOCAL_SCAN_CACHE", "1")
    monkeypatch.setenv("ALETHEORE_FILE_CACHE_PATH", str(db))
    find_secrets(repo)
    assert db.exists() and not (repo / ".aletheore" / "file-cache.db").exists()


def test_a_result_is_not_stored_if_the_file_changed_while_it_was_computed(repo, monkeypatch):
    import aletheore.secrets as secrets

    real = secrets._scan_many_for_secrets

    def edit_mid_scan(jobs):
        out = real(jobs)
        (repo / "a.py").write_text("nothing here\n")
        return out

    monkeypatch.setattr(secrets, "_scan_many_for_secrets", edit_mid_scan)
    find_secrets(repo)
    monkeypatch.setattr(secrets, "_scan_many_for_secrets", real)
    file_cache._hash_memo.clear()
    assert find_secrets(repo)["findings"] == []


def test_line_counts_are_right_for_a_relative_repo_path(repo, monkeypatch):
    # With a relative "." the walk yields "ab/f.py" (no "./"); the cache keys
    # must still be the real relative paths, or two files collide on one key.
    (repo / "ab").mkdir()
    (repo / "cb").mkdir()
    (repo / "ab" / "f.py").write_text("x = 1\n")
    (repo / "cb" / "f.py").write_text("x = 1\ny = 2\nz = 3\n")
    expected = detect_languages(repo)
    monkeypatch.chdir(repo)
    assert detect_languages(Path(".")) == expected
    assert detect_languages(Path(".")) == expected  # and again from the cache


def test_hash_memo_holds_one_entry_per_file(repo):
    import os

    target = repo / "a.py"
    for i in range(5):
        target.write_text(f"v = {i}\n")
        os.utime(target, ns=(1_000_000_000 * (i + 1), 1_000_000_000 * (i + 1)))
        digest = file_cache.content_hashes([target])[target]
        assert digest == file_cache._hash_one(target)
    assert list(file_cache._hash_memo) == [str(target)]


def test_hash_memo_rehashes_same_size_edit_when_mtime_is_restored(repo):
    import os

    target = repo / "same-size.py"
    original = b"value = 111\n"
    changed = b"value = 222\n"
    assert len(original) == len(changed)
    target.write_bytes(original)
    original_stat = target.stat()
    old_digest = file_cache.content_hashes([target])[target]

    target.write_bytes(changed)
    os.utime(target, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))

    digest = file_cache.content_hashes([target])[target]
    assert digest == file_cache._hash_one(target)
    assert digest != old_digest


def test_large_file_hash_is_cached_without_a_size_cap(repo):
    target = repo / "large.py"
    target.write_bytes(b"x" * (3 * 1024 * 1024 + 17))
    calls = []

    def compute(jobs):
        calls.append([relative for _path, relative in jobs])
        return ["large-file-result" for _path, _relative in jobs]

    first = file_cache.cached_per_file(
        repo, "large-file-test", "v1", [(target, "large.py")], compute
    )
    second = file_cache.cached_per_file(
        repo, "large-file-test", "v1", [(target, "large.py")], compute
    )

    assert file_cache._hash_one(target) is not None
    assert first == second == ["large-file-result"]
    assert calls == [["large.py"]]


def test_hash_memo_is_bounded_and_evicts_oldest_first(repo, monkeypatch):
    # Real bug found via audit of PR #985 (#1004): _hash_memo was a plain,
    # never-cleared dict. The hosted scan-worker checks out every job into a
    # freshly generated temp dir (unique absolute paths every time), so none
    # of its entries are ever a future hit - a long-lived worker handling
    # thousands of jobs over its uptime grew this dict without bound. Caps it
    # at a small size here to prove eviction actually happens, rather than
    # creating _HASH_MEMO_MAX_ENTRIES real files to hit the real cap.
    monkeypatch.setattr(file_cache, "_HASH_MEMO_MAX_ENTRIES", 3)

    paths = []
    for i in range(5):
        path = repo / f"f{i}.py"
        path.write_text(f"v = {i}\n")
        paths.append(path)
        file_cache.content_hashes([path])

    # Oldest-first eviction: f0 and f1 were inserted before the cap was first
    # exceeded (at the 4th insert) and are gone; the 3 most recent remain.
    assert set(file_cache._hash_memo) == {str(paths[2]), str(paths[3]), str(paths[4])}
    assert len(file_cache._hash_memo) == 3


def test_hash_memo_eviction_does_not_affect_correctness(repo, monkeypatch):
    # An evicted entry just means a re-hash on next access (slower), never a
    # wrong digest - re-stats and re-hashes exactly like a cold cache would.
    monkeypatch.setattr(file_cache, "_HASH_MEMO_MAX_ENTRIES", 1)

    a = repo / "a.py"
    b = repo / "b.py"
    expected_a = file_cache.content_hashes([a])[a]
    file_cache.content_hashes([b])  # evicts a's entry under the cap of 1
    assert str(a) not in file_cache._hash_memo

    assert file_cache.content_hashes([a])[a] == expected_a


def test_hash_memo_survives_a_concurrent_eviction_between_lookup_and_recency_bump(repo, monkeypatch):
    # content_hashes does get() then move_to_end(). If another thread's scan
    # evicts that key in between, move_to_end raises KeyError; the hash already
    # in hand must still be returned instead of crashing the scan.
    from collections import OrderedDict

    class _EvictingMemo(OrderedDict):
        def move_to_end(self, key, last=True):
            self.pop(key, None)  # simulate the other thread's eviction
            raise KeyError(key)

    path = next(iter(repo.rglob("*.py")), None) or next(p for p in repo.rglob("*") if p.is_file())
    expected = file_cache.content_hashes([path])[path]
    memo = _EvictingMemo(file_cache._hash_memo)
    monkeypatch.setattr(file_cache, "_hash_memo", memo)

    assert file_cache.content_hashes([path])[path] == expected


def test_content_hashes_is_thread_safe_under_concurrent_eviction(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(file_cache, "_HASH_MEMO_MAX_ENTRIES", 2)
    file_cache._hash_memo.clear()
    files = []
    for i in range(6):
        p = tmp_path / f"f{i}.py"
        p.write_text(f"val = {i}\n", encoding="utf-8")
        files.append(p)
    expected = {p: file_cache._hash_one(p) for p in files}

    def worker(_idx: int):
        for _ in range(15):
            got = file_cache.content_hashes(files)
            assert got == expected

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(worker, range(6)))

    assert len(file_cache._hash_memo) <= 2


def test_file_cache_closes_connection_when_schema_setup_fails(tmp_path, monkeypatch):
    import sqlite3

    closed = {"called": False}

    class _FakeConn:
        def execute(self, *_a, **_k):
            raise sqlite3.OperationalError("disk I/O error")

        def close(self):
            closed["called"] = True

    monkeypatch.setattr(file_cache.sqlite3, "connect", lambda *_a, **_k: _FakeConn())
    with pytest.raises(sqlite3.OperationalError):
        file_cache.FileCache(tmp_path / "broken.db")
    assert closed["called"] is True

