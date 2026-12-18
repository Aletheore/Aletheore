from pathlib import Path

import pytest

from aletheore.static_analysis.lock_order_scanner import find_lock_order_inversions
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION


_REVERSED_LOCK_ORDER = {
    ".py": """def first():
    with lock_a:
        with lock_b:
            work()

def second():
    with lock_b:
        with lock_a:
            work()
""",
    ".js": """async function first() { await lock_a.acquire(); await lock_b.acquire(); work(); lock_b.release(); lock_a.release(); }
async function second() { await lock_b.acquire(); await lock_a.acquire(); work(); lock_a.release(); lock_b.release(); }
""",
    ".ts": """async function first() { await lock_a.acquire(); await lock_b.acquire(); work(); lock_b.release(); lock_a.release(); }
async function second() { await lock_b.acquire(); await lock_a.acquire(); work(); lock_a.release(); lock_b.release(); }
""",
    ".go": """func first() { lock_a.Lock(); lock_b.Lock(); work(); lock_b.Unlock(); lock_a.Unlock() }
func second() { lock_b.Lock(); lock_a.Lock(); work(); lock_a.Unlock(); lock_b.Unlock() }
""",
    ".rs": """fn first() { let _a = lock_a.lock().unwrap(); let _b = lock_b.lock().unwrap(); work(); }
fn second() { let _b = lock_b.lock().unwrap(); let _a = lock_a.lock().unwrap(); work(); }
""",
    ".java": """void first() { synchronized (lock_a) { synchronized (lock_b) { work(); } } }
void second() { synchronized (lock_b) { synchronized (lock_a) { work(); } } }
""",
    ".kt": """fun first() { synchronized(lock_a) { synchronized(lock_b) { work() } } }
fun second() { synchronized(lock_b) { synchronized(lock_a) { work() } } }
""",
    ".cs": """class Locking {
void First() { lock (lock_a) { lock (lock_b) { Work(); } } }
void Second() { lock (lock_b) { lock (lock_a) { Work(); } } }
}
""",
    ".rb": """def first; lock_a.synchronize { lock_b.synchronize { work() } }; end
def second; lock_b.synchronize { lock_a.synchronize { work() } }; end
""",
    ".php": """<?php
function first() { flock($lock_a, LOCK_EX); flock($lock_b, LOCK_EX); work(); flock($lock_b, LOCK_UN); flock($lock_a, LOCK_UN); }
function second() { flock($lock_b, LOCK_EX); flock($lock_a, LOCK_EX); work(); flock($lock_a, LOCK_UN); flock($lock_b, LOCK_UN); }
""",
    ".swift": """func first() { lock_a.lock(); lock_b.lock(); work(); lock_b.unlock(); lock_a.unlock() }
func second() { lock_b.lock(); lock_a.lock(); work(); lock_a.unlock(); lock_b.unlock() }
""",
    ".c": """void first() { pthread_mutex_lock(&lock_a); pthread_mutex_lock(&lock_b); work(); pthread_mutex_unlock(&lock_b); pthread_mutex_unlock(&lock_a); }
void second() { pthread_mutex_lock(&lock_b); pthread_mutex_lock(&lock_a); work(); pthread_mutex_unlock(&lock_a); pthread_mutex_unlock(&lock_b); }
""",
    ".cpp": """void first() { lock_a.lock(); lock_b.lock(); work(); lock_b.unlock(); lock_a.unlock(); }
void second() { lock_b.lock(); lock_a.lock(); work(); lock_a.unlock(); lock_b.unlock(); }
""",
}


def test_fixtures_cover_every_supported_source_language():
    assert {LANGUAGE_BY_EXTENSION[extension][0] for extension in _REVERSED_LOCK_ORDER} == {
        "c", "cpp", "csharp", "go", "java", "javascript", "kotlin", "php", "python",
        "ruby", "rust", "swift", "typescript",
    }


@pytest.mark.parametrize("extension", sorted(_REVERSED_LOCK_ORDER))
def test_reports_opposite_lock_order_across_supported_languages(tmp_path, extension):
    (tmp_path / f"locks{extension}").write_text(_REVERSED_LOCK_ORDER[extension])

    result = find_lock_order_inversions(tmp_path)

    assert len(result["findings"]) == 1
    finding = result["findings"][0]
    assert finding["tool"] == "lock_order"
    assert finding["rule_id"] == "opposite-lock-order"
    assert finding["severity"] == "minor"
    assert finding["hint"] is True
    assert "first" in finding["message"].lower()
    assert "second" in finding["message"].lower()


def test_same_order_in_all_functions_is_not_reported(tmp_path):
    (tmp_path / "locks.go").write_text(
        "func first() { lock_a.Lock(); lock_b.Lock(); work(); lock_b.Unlock(); lock_a.Unlock() }\n"
        "func second() { lock_a.Lock(); lock_b.Lock(); work(); lock_b.Unlock(); lock_a.Unlock() }\n"
    )

    assert find_lock_order_inversions(tmp_path)["findings"] == []


def test_non_overlapping_acquisitions_are_not_reported(tmp_path):
    (tmp_path / "locks.go").write_text(
        "func first() { lock_a.Lock(); work(); lock_a.Unlock(); lock_b.Lock(); work(); lock_b.Unlock() }\n"
        "func second() { lock_b.Lock(); work(); lock_b.Unlock(); lock_a.Lock(); work(); lock_a.Unlock() }\n"
    )

    assert find_lock_order_inversions(tmp_path)["findings"] == []


def test_overloaded_functions_are_kept_as_distinct_lock_order_sites(tmp_path):
    (tmp_path / "locks.java").write_text(
        "class Locks {\n"
        "  void process(int value) { synchronized (lock_a) { synchronized (lock_b) { work(); } } }\n"
        "  void process(String value) { synchronized (lock_b) { synchronized (lock_a) { work(); } } }\n"
        "}\n"
    )

    result = find_lock_order_inversions(tmp_path)

    assert len(result["findings"]) == 1
    assert result["findings"][0]["path"] == "locks.java"


def test_unrelated_lock_apis_and_comments_are_not_reported(tmp_path):
    (tmp_path / "locks.py").write_text(
        "# with lock_a: with lock_b: intentionally only a comment\n"
        "def first():\n    lock_a = make_mutex()\n    work()\n"
        "def second():\n    lock_b = make_mutex()\n    work()\n"
    )

    assert find_lock_order_inversions(Path(tmp_path))["findings"] == []
