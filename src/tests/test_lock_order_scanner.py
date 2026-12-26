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

_HELPER_LOCK_ORDER = {
    ".py": """def acquire_pair(first, second):
    with first:
        with second:
            work()

def forward():
    a = lock_a
    b = lock_b
    acquire_pair(a, b)

def reverse():
    a = lock_b
    b = lock_a
    acquire_pair(a, b)
""",
    ".go": """func acquirePair(first *sync.Mutex, second *sync.Mutex) { first.Lock(); second.Lock(); work(); second.Unlock(); first.Unlock() }
func forward() { acquirePair(lock_a, lock_b) }
func reverse() { acquirePair(lock_b, lock_a) }
""",
    ".js": """function acquirePair(first, second) { first.acquire(); second.acquire(); work(); second.release(); first.release(); }
function forward() { acquirePair(lock_a, lock_b); }
function reverse() { acquirePair(lock_b, lock_a); }
""",
    ".ts": """function acquirePair(first: Mutex, second: Mutex) { first.acquire(); second.acquire(); work(); second.release(); first.release(); }
function forward() { acquirePair(lock_a, lock_b); }
function reverse() { acquirePair(lock_b, lock_a); }
""",
    ".java": """class Locks {
void acquirePair(Object first, Object second) { synchronized (first) { synchronized (second) { work(); } } }
void forward() { acquirePair(lock_a, lock_b); }
void reverse() { acquirePair(lock_b, lock_a); }
}


""",
    ".cs": """class Locks {
void AcquirePair(object first, object second) { lock (first) { lock (second) { Work(); } } }
void Forward() { AcquirePair(lock_a, lock_b); }
void Reverse() { AcquirePair(lock_b, lock_a); }
}
""",
    ".kt": """fun acquirePair(first: Any, second: Any) { synchronized(first) { synchronized(second) { work() } } }
fun forward() { acquirePair(lock_a, lock_b) }
fun reverse() { acquirePair(lock_b, lock_a) }
""",
    ".php": """<?php
function acquirePair($first, $second) { flock($first, LOCK_EX); flock($second, LOCK_EX); work(); flock($second, LOCK_UN); flock($first, LOCK_UN); }
function forward() { acquirePair($lock_a, $lock_b); }
function reverse() { acquirePair($lock_b, $lock_a); }
""",
    ".rb": """def acquire_pair(first, second); first.synchronize { second.synchronize { work() } }; end
def forward; acquire_pair(lock_a, lock_b); end
def reverse; acquire_pair(lock_b, lock_a); end
""",
    ".rs": """fn acquire_pair(first: &Mutex, second: &Mutex) { let _a = first.lock().unwrap(); let _b = second.lock().unwrap(); work(); }
fn forward() { acquire_pair(&lock_a, &lock_b); }
fn reverse() { acquire_pair(&lock_b, &lock_a); }
""",
    ".swift": """func acquirePair(first: Lock, second: Lock) { first.lock(); second.lock(); work(); second.unlock(); first.unlock() }
func forward() { acquirePair(first: lock_a, second: lock_b) }
func reverse() { acquirePair(first: lock_b, second: lock_a) }
""",
    ".c": """void acquirePair(pthread_mutex_t *first, pthread_mutex_t *second) { pthread_mutex_lock(first); pthread_mutex_lock(second); work(); pthread_mutex_unlock(second); pthread_mutex_unlock(first); }
void forward() { acquirePair(&lock_a, &lock_b); }
void reverse() { acquirePair(&lock_b, &lock_a); }
""",
    ".cpp": """void acquirePair(Mutex& first, Mutex& second) { first.lock(); second.lock(); work(); second.unlock(); first.unlock(); }
void forward() { acquirePair(lock_a, lock_b); }
void reverse() { acquirePair(lock_b, lock_a); }
""",
}


_CHAINED_HELPER_LOCK_ORDER = {
    ".py": """def acquire_pair(first, second):
    with first:
        with second:
            work()
def wrapper(one, two): acquire_pair(one, two)
def forward(): wrapper(lock_a, lock_b)
def reverse(): wrapper(lock_b, lock_a)
""",
    ".js": """function acquirePair(first, second) { first.acquire(); second.acquire(); work(); second.release(); first.release(); }
function wrapper(one, two) { acquirePair(one, two); }
function forward() { wrapper(lock_a, lock_b); }
function reverse() { wrapper(lock_b, lock_a); }
""",
    ".ts": """function acquirePair(first: Mutex, second: Mutex) { first.acquire(); second.acquire(); work(); second.release(); first.release(); }
function wrapper(one: Mutex, two: Mutex) { acquirePair(one, two); }
function forward() { wrapper(lock_a, lock_b); }
function reverse() { wrapper(lock_b, lock_a); }
""",
    ".go": """func acquirePair(first *sync.Mutex, second *sync.Mutex) { first.Lock(); second.Lock(); work(); second.Unlock(); first.Unlock() }
func wrapper(one *sync.Mutex, two *sync.Mutex) { acquirePair(one, two) }
func forward() { wrapper(lock_a, lock_b) }
func reverse() { wrapper(lock_b, lock_a) }
""",
    ".rs": """fn acquire_pair(first: &Mutex, second: &Mutex) { let _a = first.lock().unwrap(); let _b = second.lock().unwrap(); work(); }
fn wrapper(one: &Mutex, two: &Mutex) { acquire_pair(one, two); }
fn forward() { wrapper(&lock_a, &lock_b); }
fn reverse() { wrapper(&lock_b, &lock_a); }
""",
    ".java": """class Locks {
void acquirePair(Object first, Object second) { synchronized (first) { synchronized (second) { work(); } } }
void wrapper(Object one, Object two) { acquirePair(one, two); }
void forward() { wrapper(lock_a, lock_b); }
void reverse() { wrapper(lock_b, lock_a); }
}
""",
    ".kt": """fun acquirePair(first: Any, second: Any) { synchronized(first) { synchronized(second) { work() } } }
fun wrapper(one: Any, two: Any) { acquirePair(one, two) }
fun forward() { wrapper(lock_a, lock_b) }
fun reverse() { wrapper(lock_b, lock_a) }
""",
    ".cs": """class Locks {
void AcquirePair(object first, object second) { lock (first) { lock (second) { Work(); } } }
void Wrapper(object one, object two) { AcquirePair(one, two); }
void Forward() { Wrapper(lock_a, lock_b); }
void Reverse() { Wrapper(lock_b, lock_a); }
}
""",
    ".php": """<?php
function acquirePair($first, $second) { flock($first, LOCK_EX); flock($second, LOCK_EX); work(); flock($second, LOCK_UN); flock($first, LOCK_UN); }
function wrapper($one, $two) { acquirePair($one, $two); }
function forward() { wrapper($lock_a, $lock_b); }
function reverse() { wrapper($lock_b, $lock_a); }
""",
    ".rb": """def acquire_pair(first, second); first.synchronize { second.synchronize { work() } }; end
def wrapper(one, two); acquire_pair(one, two); end
def forward; wrapper(lock_a, lock_b); end
def reverse; wrapper(lock_b, lock_a); end
""",
    ".swift": """func acquirePair(_ first: Lock, _ second: Lock) { first.lock(); second.lock(); work(); second.unlock(); first.unlock() }
func wrapper(_ one: Lock, _ two: Lock) { acquirePair(one, two) }
func forward() { wrapper(lock_a, lock_b) }
func reverse() { wrapper(lock_b, lock_a) }
""",
    ".c": """void acquirePair(pthread_mutex_t *first, pthread_mutex_t *second) { pthread_mutex_lock(first); pthread_mutex_lock(second); work(); pthread_mutex_unlock(second); pthread_mutex_unlock(first); }
void wrapper(pthread_mutex_t *one, pthread_mutex_t *two) { acquirePair(one, two); }
void forward() { wrapper(&lock_a, &lock_b); }
void reverse() { wrapper(&lock_b, &lock_a); }
""",
    ".cpp": """void acquirePair(Mutex& first, Mutex& second) { first.lock(); second.lock(); work(); second.unlock(); first.unlock(); }
void wrapper(Mutex& one, Mutex& two) { acquirePair(one, two); }
void forward() { wrapper(lock_a, lock_b); }
void reverse() { wrapper(lock_b, lock_a); }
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


def test_conditional_alias_reassignment_is_not_used_as_global_lock_identity(tmp_path):
    (tmp_path / "conditional_aliases.py").write_text(
        "def first():\n"
        "    selected = lock_a\n"
        "    if condition:\n"
        "        selected = lock_b\n"
        "    with selected:\n"
        "        work()\n"
        "def second():\n"
        "    selected = lock_b\n"
        "    if condition:\n"
        "        selected = lock_a\n"
        "    with selected:\n"
        "        work()\n"
    )

    # Neither post-branch lock identity is proven: the branch may or may not
    # overwrite the alias, so the two scopes must not form a fabricated cycle.
    assert find_lock_order_inversions(tmp_path)["findings"] == []


def test_conditional_non_alias_write_invalidates_prior_lock_identity(tmp_path):
    (tmp_path / "conditional_non_alias.py").write_text(
        "def first():\n"
        "    selected = lock_a\n"
        "    if condition:\n"
        "        selected = make_lock()\n"
        "    with selected:\n"
        "        work()\n"
        "def second():\n"
        "    selected = lock_b\n"
        "    if condition:\n"
        "        selected = make_lock()\n"
        "    with selected:\n"
        "        work()\n"
    )

    assert find_lock_order_inversions(tmp_path)["findings"] == []


def test_short_circuit_alias_assignment_is_not_used_as_global_lock_identity(tmp_path):
    (tmp_path / "short_circuit_alias.py").write_text(
        "def first():\n"
        "    selected = lock_a\n"
        "    condition and (selected := lock_b)\n"
        "    with selected:\n"
        "        work()\n"
        "def second():\n"
        "    selected = lock_b\n"
        "    condition and (selected := lock_a)\n"
        "    with selected:\n"
        "        work()\n"
    )

    assert find_lock_order_inversions(tmp_path)["findings"] == []


def test_conditional_alias_reassignment_is_not_instantiated_at_helper_call(tmp_path):
    (tmp_path / "helpers.py").write_text(
        "def acquire_pair(first, second):\n"
        "    with first:\n"
        "        with second:\n"
        "            work()\n"
    )
    (tmp_path / "callers.py").write_text(
        "from helpers import acquire_pair\n"
        "def forward():\n"
        "    first = lock_a\n"
        "    second = lock_b\n"
        "    if condition: first = lock_b\n"
        "    acquire_pair(first, second)\n"
        "def reverse():\n"
        "    first = lock_b\n"
        "    second = lock_a\n"
        "    if condition: first = lock_a\n"
        "    acquire_pair(first, second)\n"
    )

    assert find_lock_order_inversions(tmp_path)["findings"] == []


@pytest.mark.parametrize("extension", sorted(_HELPER_LOCK_ORDER))
def test_instantiates_same_file_helper_lock_order_at_call_sites(tmp_path, extension):
    (tmp_path / f"helpers{extension}").write_text(_HELPER_LOCK_ORDER[extension])

    result = find_lock_order_inversions(tmp_path)

    assert len(result["findings"]) == 1
    assert "via" in result["findings"][0]["message"] or "reverse" in result["findings"][0]["message"].lower()


def test_helper_calls_with_matching_identity_order_stay_quiet(tmp_path):
    (tmp_path / "helpers.py").write_text(
        "def acquire_pair(first, second):\n"
        "    with first:\n"
        "        with second:\n"
        "            work()\n"
        "def forward():\n"
        "    acquire_pair(lock_a, lock_b)\n"
        "def reverse():\n"
        "    acquire_pair(lock_a, lock_b)\n"
    )

    assert find_lock_order_inversions(tmp_path)["findings"] == []


@pytest.mark.parametrize("extension", sorted(_CHAINED_HELPER_LOCK_ORDER))
def test_instantiates_chained_same_file_helpers_in_supported_languages(tmp_path, extension):
    (tmp_path / f"chained{extension}").write_text(_CHAINED_HELPER_LOCK_ORDER[extension])

    result = find_lock_order_inversions(tmp_path)

    assert len(result["findings"]) == 1
    assert result["findings"][0]["rule_id"] == "opposite-lock-order"


@pytest.mark.parametrize("extension", sorted(_CHAINED_HELPER_LOCK_ORDER))
def test_chained_helpers_with_same_lock_order_stay_quiet(tmp_path, extension):
    source = _CHAINED_HELPER_LOCK_ORDER[extension]
    source = source.replace("&lock_b, &lock_a", "&lock_a, &lock_b")
    source = source.replace("$lock_b, $lock_a", "$lock_a, $lock_b")
    source = source.replace("lock_b, lock_a", "lock_a, lock_b")
    (tmp_path / f"chained{extension}").write_text(source)

    assert find_lock_order_inversions(tmp_path)["findings"] == []


def test_instantiates_unambiguous_cross_file_helper_with_local_aliases(tmp_path):
    (tmp_path / "lock_helpers.py").write_text(
        "def acquire_pair(first, second):\n"
        "    with first:\n"
        "        with second:\n"
        "            work()\n"
    )
    (tmp_path / "callers.py").write_text(
        "from lock_helpers import acquire_pair\n"
        "def forward():\n"
        "    first = lock_a\n"
        "    second = lock_b\n"
        "    acquire_pair(first, second)\n"
        "def reverse():\n"
        "    first = lock_b\n"
        "    second = lock_a\n"
        "    acquire_pair(first, second)\n"
    )

    result = find_lock_order_inversions(tmp_path)

    assert len(result["findings"]) == 1
    assert result["findings"][0]["path"] == "callers.py"
    assert "via acquire_pair" in result["findings"][0]["message"]


def test_cross_file_helper_with_same_lock_identity_order_stays_quiet(tmp_path):
    (tmp_path / "lock_helpers.py").write_text(
        "def acquire_pair(first, second):\n"
        "    with first:\n"
        "        with second:\n"
        "            work()\n"
    )
    (tmp_path / "callers.py").write_text(
        "from lock_helpers import acquire_pair\n"
        "def first():\n"
        "    acquire_pair(lock_a, lock_b)\n"
        "def second():\n"
        "    acquire_pair(lock_a, lock_b)\n"
    )

    assert find_lock_order_inversions(tmp_path)["findings"] == []


def test_instantiates_cross_file_wrapper_that_calls_a_local_lock_helper(tmp_path):
    (tmp_path / "lock_helpers.py").write_text(
        "def acquire_pair(first, second):\n"
        "    with first:\n"
        "        with second:\n"
        "            work()\n"
        "def wrapper(one, two):\n"
        "    acquire_pair(one, two)\n"
    )
    (tmp_path / "callers.py").write_text(
        "from lock_helpers import wrapper\n"
        "def forward(): wrapper(lock_a, lock_b)\n"
        "def reverse(): wrapper(lock_b, lock_a)\n"
    )

    result = find_lock_order_inversions(tmp_path)

    assert len(result["findings"]) == 1
    assert result["findings"][0]["path"] == "callers.py"
    assert "via wrapper" in result["findings"][0]["message"]


def test_cross_file_wrapper_with_same_lock_order_stays_quiet(tmp_path):
    (tmp_path / "lock_helpers.py").write_text(
        "def acquire_pair(first, second):\n"
        "    with first:\n"
        "        with second:\n"
        "            work()\n"
        "def wrapper(one, two):\n"
        "    acquire_pair(one, two)\n"
    )
    (tmp_path / "callers.py").write_text(
        "from lock_helpers import wrapper\n"
        "def forward(): wrapper(lock_a, lock_b)\n"
        "def second(): wrapper(lock_a, lock_b)\n"
    )

    assert find_lock_order_inversions(tmp_path)["findings"] == []


@pytest.mark.parametrize(
    ("extension", "helper_source", "caller_source"),
    [
        (
            ".py",
            "def acquire_pair(first, second):\n"
            "    with first:\n"
            "        with second:\n"
            "            work()\n",
            "from lock_helpers import acquire_pair\n"
            "def forward(): acquire_pair(lock_a, lock_b)\n"
            "def reverse(): acquire_pair(lock_b, lock_a)\n",
        ),
        (
            ".js",
            "function acquirePair(first, second) { first.acquire(); second.acquire(); work(); second.release(); first.release(); }\n",
            "function forward() { acquirePair(lock_a, lock_b); }\n"
            "function reverse() { acquirePair(lock_b, lock_a); }\n",
        ),
        (
            ".ts",
            "function acquirePair(first: Mutex, second: Mutex) { first.acquire(); second.acquire(); work(); second.release(); first.release(); }\n",
            "function forward() { acquirePair(lock_a, lock_b); }\n"
            "function reverse() { acquirePair(lock_b, lock_a); }\n",
        ),
        (
            ".go",
            "package sample\n"
            "import \"sync\"\n"
            "func acquirePair(first *sync.Mutex, second *sync.Mutex) { first.Lock(); second.Lock(); work(); second.Unlock(); first.Unlock() }\n",
            "package sample\n"
            "func forward() { acquirePair(lock_a, lock_b) }\n"
            "func reverse() { acquirePair(lock_b, lock_a) }\n",
        ),
        (
            ".rs",
            "fn acquire_pair(first: &Mutex, second: &Mutex) { let _a = first.lock().unwrap(); let _b = second.lock().unwrap(); work(); }\n",
            "fn forward() { acquire_pair(&lock_a, &lock_b); }\n"
            "fn reverse() { acquire_pair(&lock_b, &lock_a); }\n",
        ),
        (
            ".c",
            "void acquirePair(pthread_mutex_t *first, pthread_mutex_t *second) { pthread_mutex_lock(first); pthread_mutex_lock(second); work(); pthread_mutex_unlock(second); pthread_mutex_unlock(first); }\n",
            "void forward() { acquirePair(&lock_a, &lock_b); }\n"
            "void reverse() { acquirePair(&lock_b, &lock_a); }\n",
        ),
        (
            ".cpp",
            "void acquirePair(Mutex& first, Mutex& second) { first.lock(); second.lock(); work(); second.unlock(); first.unlock(); }\n",
            "void forward() { acquirePair(lock_a, lock_b); }\n"
            "void reverse() { acquirePair(lock_b, lock_a); }\n",
        ),
        (
            ".java",
            "package sample; class LockHelpers { static void acquirePair(Object first, Object second) { synchronized (first) { synchronized (second) { work(); } } } }\n",
            "package sample; import static sample.LockHelpers.acquirePair; class Callers { void forward() { acquirePair(lock_a, lock_b); } void reverse() { acquirePair(lock_b, lock_a); } }\n",
        ),
        (
            ".kt",
            "package sample\nfun acquirePair(first: Any, second: Any) { synchronized(first) { synchronized(second) { work() } } }\n",
            "package sample\nimport sample.acquirePair\nfun forward() { acquirePair(lock_a, lock_b) }\nfun reverse() { acquirePair(lock_b, lock_a) }\n",
        ),
        (
            ".cs",
            "namespace Sample { public static class LockHelpers { public static void AcquirePair(object first, object second) { lock (first) { lock (second) { Work(); } } } } }\n",
            "using static Sample.LockHelpers; namespace Sample { class Callers { void Forward() { AcquirePair(lock_a, lock_b); } void Reverse() { AcquirePair(lock_b, lock_a); } } }\n",
        ),
        (
            ".php",
            "<?php function acquirePair($first, $second) { flock($first, LOCK_EX); flock($second, LOCK_EX); work(); flock($second, LOCK_UN); flock($first, LOCK_UN); }\n",
            "<?php function forward() { acquirePair($lock_a, $lock_b); } function reverse() { acquirePair($lock_b, $lock_a); }\n",
        ),
        (
            ".rb",
            "def acquire_pair(first, second); first.synchronize { second.synchronize { work() } }; end\n",
            "def forward; acquire_pair(lock_a, lock_b); end\n"
            "def reverse; acquire_pair(lock_b, lock_a); end\n",
        ),
        (
            ".swift",
            "func acquirePair(_ first: Lock, _ second: Lock) { first.lock(); second.lock(); work(); second.unlock(); first.unlock() }\n",
            "func forward() { acquirePair(lock_a, lock_b) }\n"
            "func reverse() { acquirePair(lock_b, lock_a) }\n",
        ),
    ],
)
def test_instantiates_cross_file_helpers_in_supported_languages(tmp_path, extension, helper_source, caller_source):
    (tmp_path / f"lock_helpers{extension}").write_text(helper_source)
    (tmp_path / f"callers{extension}").write_text(caller_source)

    result = find_lock_order_inversions(tmp_path)

    assert len(result["findings"]) == 1
    assert result["findings"][0]["path"] == f"callers{extension}"


def test_skips_ambiguous_cross_file_helper_names(tmp_path):
    helper = (
        "def acquire_pair(first, second):\n"
        "    with first:\n"
        "        with second:\n"
        "            work()\n"
    )
    (tmp_path / "helper_one.py").write_text(helper)
    (tmp_path / "helper_two.py").write_text(helper)
    (tmp_path / "callers.py").write_text(
        "def forward():\n"
        "    acquire_pair(lock_a, lock_b)\n"
        "def reverse():\n"
        "    acquire_pair(lock_b, lock_a)\n"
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


def test_lock_order_scans_source_larger_than_previous_per_file_limit(tmp_path):
    source = tmp_path / "locks.py"
    source.write_text(
        "# " + ("large source padding " * 120_000) + "\n"
        "def first():\n    with lock_a:\n        with lock_b:\n            work()\n"
        "def second():\n    with lock_b:\n        with lock_a:\n            work()\n",
        encoding="utf-8",
    )
    assert source.stat().st_size > 2 * 1024 * 1024

    result = find_lock_order_inversions(tmp_path)

    assert len(result["findings"]) == 1
    assert result["tools_skipped"] == []
