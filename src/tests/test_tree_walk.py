import os
import stat
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from aletheore import tree_walk


def _tree(root: Path) -> Path:
    for rel in ("a/b/c/f1.txt", "a/b/f2.txt", "a/g.py", "skip/x/y.txt", "z/only.md", "empty/.keep"):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    (root / "empty" / ".keep").unlink()
    (root / "top.txt").write_text("x")
    (root / "link_to_dir").symlink_to(root / "a", target_is_directory=True)
    (root / "link_to_file").symlink_to(root / "top.txt")
    (root / "broken_link").symlink_to(root / "nowhere")
    return root


def _collect(walker, top, prune=()):
    seen = []
    for dirpath, dirnames, filenames in walker(top, followlinks=False):
        seen.append((dirpath, list(dirnames), list(filenames)))
        dirnames[:] = [d for d in dirnames if d not in prune]
    return seen


def test_walk_matches_os_walk_exactly_including_order_links_and_pruning(tmp_path):
    root = _tree(tmp_path / "repo")
    with tree_walk.scan_scope():
        for prune in ((), ("skip",), ("a", "z")):
            assert _collect(tree_walk.walk, root, prune) == _collect(os.walk, root, prune)
            assert _collect(tree_walk.walk, str(root), prune) == _collect(os.walk, str(root), prune)  # second pass: cached


def test_walk_skips_a_directory_it_cannot_read_like_os_walk(tmp_path):
    root = _tree(tmp_path / "repo")
    locked = root / "a" / "b"
    locked.chmod(0)
    try:
        if os.access(locked, os.R_OK):
            pytest.skip("permissions are not enforced here")
        with tree_walk.scan_scope():
            assert _collect(tree_walk.walk, root) == _collect(os.walk, root)
    finally:
        locked.chmod(stat.S_IRWXU)


def test_inside_a_scope_each_directory_is_listed_once_however_often_it_is_walked(tmp_path):
    root = _tree(tmp_path / "repo")
    listed = []
    real = tree_walk._read_directory
    with patch.object(tree_walk, "_read_directory", lambda d: (listed.append(str(d)), real(d))[1]):
        with tree_walk.scan_scope():
            for _ in range(5):
                _collect(tree_walk.walk, root)
    assert len(listed) == len(set(listed))


def test_a_walker_pruning_its_copy_does_not_change_what_the_next_walker_sees(tmp_path):
    root = _tree(tmp_path / "repo")
    with tree_walk.scan_scope():
        _collect(tree_walk.walk, root, prune=("a", "skip", "z"))
        assert _collect(tree_walk.walk, root) == _collect(os.walk, root)


def test_outside_a_scope_nothing_is_cached(tmp_path):
    root = _tree(tmp_path / "repo")
    first = _collect(tree_walk.walk, root)
    (root / "new.txt").write_text("x")
    assert any("new.txt" in names for _d, _dirs, names in _collect(tree_walk.walk, root))
    assert first != _collect(tree_walk.walk, root)


@pytest.mark.skipif(os.name != "posix", reason="deep directory setup uses dirfd syscalls")
def test_walk_outside_a_scope_handles_trees_deeper_than_python_recursion_limit(tmp_path):
    root = tmp_path / "deep"
    root.mkdir()
    depth = 256  # short enough for macOS's smaller path limit, deep under the lowered test recursion limit
    directory_fd = os.open(root, os.O_RDONLY)
    try:
        for _ in range(depth):
            os.mkdir("d", dir_fd=directory_fd)
            child_fd = os.open("d", os.O_RDONLY, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = child_fd
    finally:
        os.close(directory_fd)

    previous_limit = sys.getrecursionlimit()
    try:
        sys.setrecursionlimit(128)
        visited = sum(1 for _ in tree_walk.walk(root, followlinks=False))
    finally:
        sys.setrecursionlimit(previous_limit)
    assert visited == depth + 1


def test_a_new_scope_starts_with_an_empty_cache(tmp_path):
    root = _tree(tmp_path / "repo")
    with tree_walk.scan_scope():
        _collect(tree_walk.walk, root)
        (root / "mid.txt").write_text("x")
        assert not any("mid.txt" in names for _d, _dirs, names in _collect(tree_walk.walk, root))  # stale on purpose
    with tree_walk.scan_scope():
        assert any("mid.txt" in names for _d, _dirs, names in _collect(tree_walk.walk, root))


def test_scopes_nest_and_the_cache_clears_when_the_outermost_one_ends(tmp_path):
    root = _tree(tmp_path / "repo")
    with tree_walk.scan_scope():
        with tree_walk.scan_scope():
            _collect(tree_walk.walk, root)
        (root / "mid.txt").write_text("x")
        assert not any("mid.txt" in names for _d, _dirs, names in _collect(tree_walk.walk, root))
    assert any("mid.txt" in names for _d, _dirs, names in _collect(tree_walk.walk, root))


def _small_repo(root: Path) -> Path:
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "a.py").write_text("import os\n\n\ndef run():\n    return os.getcwd()\n")
    (root / "requirements.txt").write_text("requests==2.31.0\n")
    return root


def test_a_scan_lists_each_directory_once_across_all_of_its_stages(tmp_path):
    from aletheore.evidence import scan_repository

    repo = _small_repo(tmp_path / "repo").resolve()
    listed = []
    real = tree_walk._read_directory
    with patch.object(tree_walk, "_read_directory", lambda d: (listed.append(str(d)), real(d))[1]):
        scan_repository(
            repo, check_vulnerabilities=False, check_licenses=False, scan_git_history=False,
            check_static_analysis=False, edit_gitignore=False,
        )
    assert listed.count(str(repo)) == 1, listed
    assert listed.count(str(repo / "pkg")) == 1, listed


def test_a_later_scan_sees_files_added_since_the_earlier_one(tmp_path):
    from aletheore.evidence import scan_repository

    repo = _small_repo(tmp_path / "repo").resolve()
    options = dict(check_vulnerabilities=False, check_licenses=False, scan_git_history=False, check_static_analysis=False, edit_gitignore=False)
    first = scan_repository(repo, **options)
    (repo / "pkg" / "b.py").write_text("def other():\n    return 1\n")
    second = scan_repository(repo, **options)
    assert {m["path"] for m in second["repository"]["modules"]} - {m["path"] for m in first["repository"]["modules"]} == {"pkg/b.py"}


def test_a_listing_left_by_a_generator_resumed_after_its_scope_is_not_used_by_the_next_scope(tmp_path):
    (tmp_path / "a").mkdir()
    with tree_walk.scan_scope():
        walker = tree_walk.walk(str(tmp_path))
        next(walker)
    list(walker)  # resumed outside any scope: it may refill the cache
    (tmp_path / "b").mkdir()
    with tree_walk.scan_scope():
        top = next(tree_walk.walk(str(tmp_path)))
    assert sorted(top[1]) == ["a", "b"]


def test_concurrent_walkers_and_scope_teardown_never_raise_keyerror(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    root = _small_repo(tmp_path / "repo")
    for i in range(4):
        d = root / f"sub_{i}" / "nested"
        d.mkdir(parents=True, exist_ok=True)
        (d / "mod.py").write_text(f"x = {i}\n", encoding="utf-8")

    def run_scoped(_idx: int):
        for _ in range(10):
            with tree_walk.scan_scope():
                assert _collect(tree_walk.walk, root) == _collect(os.walk, root)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(run_scoped, range(6)))

    assert tree_walk._listings == {}
