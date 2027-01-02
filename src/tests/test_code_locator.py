import subprocess
from pathlib import Path

from aletheore.code_locator import extract_identifiers, locate, render_locate


def make_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    return repo


def modules_for(files: dict[str, str]) -> list[dict]:
    mods = []
    for rel, text in files.items():
        lines = text.split("\n")
        funcs, classes = [], []
        for i, line in enumerate(lines, start=1):
            stripped = line.lstrip()
            if stripped.startswith("def "):
                funcs.append({"name": stripped[4:].split("(")[0], "start_line": i, "end_line": _end(lines, i)})
            elif stripped.startswith("class "):
                classes.append({"name": stripped[6:].split("(")[0].split(":")[0], "start_line": i, "end_line": _end(lines, i)})
        mods.append({"path": rel, "language": "python", "imports": [], "imported_by": [], "symbols": {"functions": funcs, "classes": classes}})
    return mods


def _end(lines, start):
    indent = len(lines[start - 1]) - len(lines[start - 1].lstrip())
    end = start
    for j in range(start, len(lines)):
        if not lines[j].strip():
            continue
        if len(lines[j]) - len(lines[j].lstrip()) <= indent:
            break
        end = j + 1
    return end


FILES = {
    "src/fmt.py": (
        "class HelpFormatter:\n"
        "    def write_usage(self, prog, args=''):\n"
        "        prefix = 'Usage: '\n"
        "        return prefix + prog + args\n"
        "\n"
        "    def write_text(self, text):\n"
        "        return text\n"
    ),
    "src/core.py": "def invoke(ctx):\n    return ctx\n\ndef parse_args(args):\n    return args\n",
    "src/utils.py": "def echo(msg):\n    print(msg)\n",
    "tests/test_fmt.py": "def test_write_usage():\n    HelpFormatter().write_usage('x')\n",
}


def test_all_words_turns_plain_query_words_into_identifiers():
    ids, _ = extract_identifiers("write_usage formatter prefix", all_words=True)
    assert {"write_usage", "formatter", "prefix"} <= set(ids)
    plain, _ = extract_identifiers("write_usage formatter prefix")
    assert set(plain) == {"write_usage"}


def test_backticked_identifier_weighs_exactly_two_even_when_it_also_looks_codey():
    # Real audit finding (Flash Review): the docstring promises a backticked
    # identifier weighs 2 per use, but the plain-word pass ran over the
    # whole query including backtick characters, so an identifier that also
    # qualified as "codey" (has an underscore, here) matched a second time
    # for an effective weight of 3.
    ids, _ = extract_identifiers("look at `write_usage` please")
    assert ids["write_usage"] == 2


def test_backticked_identifier_inside_a_span_over_120_chars_is_still_blanked():
    # Real audit finding (Flash Review): the blanking regex used to share
    # the weight-2 extraction regex's {2,120} length cap, so a backtick
    # span longer than 120 characters (e.g. a pasted code block) wasn't
    # blanked and its identifiers leaked into the plain-word pass below.
    padding = "x" * 130
    ids, _ = extract_identifiers(f"`{padding} write_usage` please")
    assert "write_usage" not in ids


def test_locate_finds_the_file_that_defines_the_named_symbol(tmp_path):
    repo = make_repo(tmp_path, FILES)
    cands = locate("HelpFormatter write_usage", repo, modules_for(FILES), all_words=True)
    assert cands and cands[0].path == "src/fmt.py"
    assert all("test" not in c.path for c in cands)


def test_locate_and_render_stream_source_past_one_megabyte(tmp_path, monkeypatch):
    padding = "#" + ("x" * (1_000_001)) + "\n"
    files = {"src/large.py": padding + "def distinctive_symbol():\n    return distinctive_marker\n"}
    repo = make_repo(tmp_path, files)

    def reject_whole_file_read(_path):
        raise AssertionError("code locator must stream source instead of copying the full file")

    monkeypatch.setattr(Path, "read_text", reject_whole_file_read)
    candidates = locate(
        "distinctive_symbol distinctive_marker", repo, modules_for(files), all_words=True, min_score=1.0
    )
    assert candidates and candidates[0].path == "src/large.py"
    rendered = render_locate(candidates, repo)
    assert "def distinctive_symbol" in rendered
    assert "distinctive_marker" in rendered


def test_non_git_locate_streams_identifier_search(tmp_path, monkeypatch):
    files = {"src/large.py": "# " + ("padding " * 20_000) + "\ndef distinctive_symbol():\n    return distinctive_marker\n"}
    # Write the tree without `git init`: removing a .git directory fails on
    # Windows, where git marks its object files read-only.
    repo = tmp_path / "repo"
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def reject_whole_file_read(_path):
        raise AssertionError("non-git locator must search source in bounded chunks")

    monkeypatch.setattr(Path, "read_text", reject_whole_file_read)
    candidates = locate("distinctive_symbol distinctive_marker", repo, modules_for(files), all_words=True, min_score=1.0)

    assert candidates and candidates[0].path == "src/large.py"


def test_non_git_locate_scans_each_file_once_for_all_identifiers(tmp_path, monkeypatch):
    import aletheore.code_locator as code_locator

    files = {
        "src/first.py": "def distinctive_symbol():\n    return distinctive_marker\n",
        "src/second.py": "def related_helper():\n    return feature_flag\n",
    }
    repo = tmp_path / "repo"
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    scanned: list[str] = []
    original = code_locator._iter_identifier_hits

    def tracked(path, identifiers, **kwargs):
        scanned.append(path.relative_to(repo).as_posix())
        yield from original(path, identifiers, **kwargs)

    monkeypatch.setattr(code_locator, "_iter_identifier_hits", tracked)
    candidates = locate(
        "distinctive_symbol distinctive_marker feature_flag",
        repo,
        modules_for(files),
        all_words=True,
        min_score=1.0,
    )

    assert candidates and candidates[0].path == "src/first.py"
    assert sorted(scanned) == ["src/first.py", "src/second.py"]


def test_locate_returns_nothing_for_a_query_that_matches_nothing(tmp_path):
    repo = make_repo(tmp_path, FILES)
    assert locate("nonexistent_function_name", repo, modules_for(FILES), all_words=True) == []


def test_locate_keeps_partial_results_when_the_deadline_expires_mid_loop(tmp_path, monkeypatch):
    # Real audit finding (Flash Review): hitting the deadline mid-loop used
    # to discard every score already accumulated from earlier identifiers
    # via `return []` unconditionally - a large repo whose first few git
    # grep calls are slow could get "no match" despite real matches already
    # computed. time.monotonic is patched to simulate: started at 0, still
    # under deadline before the first identifier, then past it before the
    # second - the first identifier's score must survive.
    import aletheore.code_locator as code_locator

    repo = make_repo(tmp_path, FILES)
    calls = iter([0.0, 0.0, 10.0])
    monkeypatch.setattr(code_locator.time, "monotonic", lambda: next(calls))

    cands = locate(
        "HelpFormatter bogus_other_identifier",
        repo,
        modules_for(FILES),
        all_words=True,
        deadline_s=3.0,
        require_confidence=False,
    )

    assert cands and cands[0].path == "src/fmt.py"


def test_render_locate_gives_a_header_and_the_raw_function_source(tmp_path):
    repo = make_repo(tmp_path, FILES)
    cands = locate("HelpFormatter write_usage", repo, modules_for(FILES), all_words=True)
    text = render_locate(cands, repo)
    assert "src/fmt.py::HelpFormatter.write_usage L2-4\n" in text
    assert text.count("def write_usage") == 1  # the class is a signature line, its methods are not repeated
    assert "        prefix = 'Usage: '" in text  # raw code, original indentation, no escaping or line numbers
    assert "write_text" not in text  # only the function that holds the match


def test_render_locate_cuts_long_functions_and_says_how_to_get_the_rest(tmp_path):
    body = "def big_function_name():\n" + "\n".join(f"    x{i} = {i}" for i in range(100)) + "\n"
    files = {"src/big.py": body, **{f"src/other{i}.py": "def other():\n    pass\n" for i in range(12)}}
    repo = make_repo(tmp_path, files)
    cands = locate("big_function_name", repo, modules_for(files), all_words=True, require_confidence=False)
    text = render_locate(cands, repo, max_lines=10)
    assert "more lines; use aletheore_symbol_source" in text and text.count("x") < 30


def test_render_locate_respects_the_character_budget(tmp_path):
    files = {f"src/m{i}.py": f"def shared_name_{i % 2}():\n    return shared_marker\n\ndef f{i}():\n    return shared_marker\n" for i in range(6)}
    repo = make_repo(tmp_path, files)
    cands = locate("shared_marker", repo, modules_for(files), all_words=True)
    text = render_locate(cands, repo, max_chars=120)
    assert len(text) < 400


def test_a_weak_single_match_is_dropped_unless_confidence_is_waived(tmp_path):
    files = {"src/big.py": "def big_function_name():\n    pass\n", "src/other.py": "def other():\n    pass\n"}
    repo = make_repo(tmp_path, files)
    assert locate("big_function_name", repo, modules_for(files), all_words=True) == []
    assert locate("big_function_name", repo, modules_for(files), all_words=True, require_confidence=False)


def test_locate_keeps_partial_results_when_a_later_git_call_fails(tmp_path, monkeypatch):
    # An OSError/SubprocessError mid-loop stops the search but keeps what earlier identifiers already scored,
    # instead of throwing the whole result away.
    import aletheore.code_locator as code_locator

    repo = make_repo(tmp_path, FILES)
    real = code_locator._git_files_containing
    seen = []

    def flaky(repo_path, ident, candidates, timeout):
        seen.append(ident)
        if len(seen) > 1:
            raise subprocess.SubprocessError("git went away")
        return real(repo_path, ident, candidates, timeout=timeout)

    monkeypatch.setattr(code_locator, "_git_files_containing", flaky)

    cands = locate(
        "HelpFormatter bogus_other_identifier",
        repo,
        modules_for(FILES),
        all_words=True,
        require_confidence=False,
    )

    assert len(seen) == 2
    assert cands and cands[0].path == "src/fmt.py"


def test_identifier_at_scan_window_boundary_keeps_its_preceding_character(tmp_path):
    from aletheore import code_locator

    path = tmp_path / "boundary.py"
    identifier = "target_name"
    overlap = len(identifier) + 2
    safe_end = code_locator._FILE_SCAN_CHARS - overlap
    glued = "a" * (safe_end - 1) + "x" + identifier + "\n"
    path.write_text(glued + "\n" * code_locator._FILE_SCAN_CHARS)
    assert list(code_locator._iter_identifier_hits(path, [identifier])) == []

    standalone = "a" * (safe_end - 1) + " " + identifier + "\n"
    path.write_text(standalone + "\n" * code_locator._FILE_SCAN_CHARS)
    assert list(code_locator._iter_identifier_hits(path, [identifier])) == [(1, identifier)]

    later_line = "\n" * (safe_end - 1) + " " + identifier + "\n"
    path.write_text(later_line + "\n" * code_locator._FILE_SCAN_CHARS)
    assert list(code_locator._iter_identifier_hits(path, [identifier])) == [(safe_end, identifier)]

def test_locate_path_mention_requires_segment_boundary(tmp_path):
    files = {
        "src/app.py": "def run_app():\n    return 1\n",
        "src/webapp.py": "def run_webapp():\n    return 2\n",
        "src/whatsapp.py": "def run_whatsapp():\n    return 3\n",
    }
    repo = make_repo(tmp_path, files)
    cands = locate("check src/app.py and app.py", repo, modules_for(files), all_words=True)
    assert [c.path for c in cands] == ["src/app.py"]
    assert cands[0].path_hit is True


def test_locate_path_mention_keeps_the_dot_of_a_dot_folder_or_file(tmp_path):
    files = {".github/scripts/build.py": "x = 1\n", ".eslintrc.js": "y\n", "src/app.py": "z = 1\n"}
    repo = make_repo(tmp_path, files)
    for mention, path in (
        (".github/scripts/build.py", ".github/scripts/build.py"),
        ("./.github/scripts/build.py", ".github/scripts/build.py"),
        (".eslintrc.js", ".eslintrc.js"),
        ("../src/app.py", "src/app.py"),
        ("/src/app.py", "src/app.py"),
    ):
        assert [c.path for c in locate(f"fix {mention}", repo, modules_for(files)) if c.path_hit] == [path], mention


def _locate_repo(tmp_path):
    files = {f"f{i}.py": f"def filler_{i}():\n    pass\n" for i in range(8)}
    files["facturación.py"] = "def compute_invoice_total():\n    return 1\n"
    files["job.py"] = "def run_job():\n    return post_ledger_entry()\n"
    return make_repo(tmp_path, files), files


def test_a_definition_in_a_file_not_yet_added_to_git_is_found(tmp_path):
    repo, files = _locate_repo(tmp_path)
    files["ledger.py"] = "def post_ledger_entry():\n    return 1\n"
    (repo / "ledger.py").write_text(files["ledger.py"])
    found = locate("post_ledger_entry", repo, modules_for(files), all_words=True, require_confidence=False)
    assert render_locate(found, repo).startswith("ledger.py::post_ledger_entry")


def test_a_file_with_a_non_ascii_name_is_found(tmp_path):
    repo, files = _locate_repo(tmp_path)
    found = locate("compute_invoice_total", repo, modules_for(files), all_words=True, require_confidence=False)
    assert [c.path for c in found] == ["facturación.py"]


def test_the_users_git_settings_do_not_change_what_is_found(tmp_path):
    repo, files = _locate_repo(tmp_path)
    for name, value in (("color.ui", "always"), ("grep.column", "true"), ("grep.fullName", "true")):
        subprocess.run(["git", "config", name, value], cwd=repo, check=True)
    found = locate("run_job", repo, modules_for(files), all_words=True, require_confidence=False)
    assert [c.path for c in found] == ["job.py"]
