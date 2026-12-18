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

_ALIASED_LOCK_ORDER = {
    ".py": """def first():
    a = lock_a
    b = lock_b
    with a:
        with b:
            work()

def second():
    b = lock_b
    a = lock_a
    with b:
        with a:
            work()
""",
    ".js": """function first() { const a = lock_a; const b = lock_b; a.acquire(); b.acquire(); work(); b.release(); a.release(); }
function second() { const b = lock_b; const a = lock_a; b.acquire(); a.acquire(); work(); a.release(); b.release(); }
""",
    ".go": """func first() { a := lock_a; b := lock_b; a.Lock(); b.Lock(); work(); b.Unlock(); a.Unlock() }
func second() { b := lock_b; a := lock_a; b.Lock(); a.Lock(); work(); a.Unlock(); b.Unlock() }
""",
    ".java": """class Locks {
void first() { Object a = lock_a; Object b = lock_b; synchronized (a) { synchronized (b) { work(); } } }
void second() { Object b = lock_b; Object a = lock_a; synchronized (b) { synchronized (a) { work(); } } }
}
""",
    ".c": """void first() { pthread_mutex_t *a = &lock_a; pthread_mutex_t *b = &lock_b; pthread_mutex_lock(a); pthread_mutex_lock(b); work(); pthread_mutex_unlock(b); pthread_mutex_unlock(a); }
void second() { pthread_mutex_t *b = &lock_b; pthread_mutex_t *a = &lock_a; pthread_mutex_lock(b); pthread_mutex_lock(a); work(); pthread_mutex_unlock(a); pthread_mutex_unlock(b); }
""",
    ".cpp": """void first() { auto a = lock_a; auto b = lock_b; a.lock(); b.lock(); work(); b.unlock(); a.unlock(); }
void second() { auto b = lock_b; auto a = lock_a; b.lock(); a.lock(); work(); a.unlock(); b.unlock(); }
""",
    ".cs": """class Locks {
void First() { object a = lock_a; object b = lock_b; lock (a) { lock (b) { Work(); } } }
void Second() { object b = lock_b; object a = lock_a; lock (b) { lock (a) { Work(); } } }
}
""",
    ".kt": """fun first() { val a = lock_a; val b = lock_b; synchronized(a) { synchronized(b) { work() } } }
fun second() { val b = lock_b; val a = lock_a; synchronized(b) { synchronized(a) { work() } } }
""",
    ".php": """<?php
function first() { $a = $lock_a; $b = $lock_b; flock($a, LOCK_EX); flock($b, LOCK_EX); work(); flock($b, LOCK_UN); flock($a, LOCK_UN); }
function second() { $b = $lock_b; $a = $lock_a; flock($b, LOCK_EX); flock($a, LOCK_EX); work(); flock($a, LOCK_UN); flock($b, LOCK_UN); }
""",
    ".rb": """def first; a = lock_a; b = lock_b; a.synchronize { b.synchronize { work() } }; end
def second; b = lock_b; a = lock_a; b.synchronize { a.synchronize { work() } }; end
""",
    ".rs": """fn first() { let a = lock_a; let b = lock_b; let _ga = a.lock().unwrap(); let _gb = b.lock().unwrap(); work(); }
fn second() { let b = lock_b; let a = lock_a; let _gb = b.lock().unwrap(); let _ga = a.lock().unwrap(); work(); }
""",
    ".swift": """func first() { let a = lock_a; let b = lock_b; a.lock(); b.lock(); work(); b.unlock(); a.unlock() }
func second() { let b = lock_b; let a = lock_a; b.lock(); a.lock(); work(); a.unlock(); b.unlock() }
""",
    ".ts": """function first() { const a = lock_a; const b = lock_b; a.acquire(); b.acquire(); work(); b.release(); a.release(); }
function second() { const b = lock_b; const a = lock_a; b.acquire(); a.acquire(); work(); a.release(); b.release(); }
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


@pytest.mark.parametrize("extension", sorted(_ALIASED_LOCK_ORDER))
def test_resolves_local_lock_aliases(tmp_path, extension):
    (tmp_path / f"aliases{extension}").write_text(_ALIASED_LOCK_ORDER[extension])

    result = find_lock_order_inversions(tmp_path)

    assert len(result["findings"]) == 1
    assert result["findings"][0]["rule_id"] == "opposite-lock-order"


def test_alias_names_do_not_create_false_inversion_when_identity_order_matches(tmp_path):
    (tmp_path / "aliases.py").write_text(
        "def first():\n"
        "    a = lock_a\n"
        "    b = lock_b\n"
        "    with a:\n"
        "        with b:\n"
        "            work()\n"
        "def second():\n"
        "    a = lock_b\n"
        "    b = lock_a\n"
        "    with b:\n"
        "        with a:\n"
        "            work()\n"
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
