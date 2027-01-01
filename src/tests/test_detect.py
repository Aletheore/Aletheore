import json
from pathlib import Path

import pytest
import yaml
import pytest

from aletheore.scanner.detect import (
    detect_ai_usage,
    detect_build_tools,
    detect_database,
    detect_environment_variables,
    detect_frameworks,
    detect_infrastructure,
    detect_languages,
    detect_monorepo,
    detect_policy_docs,
)
from tests.symlinks import symlink_or_skip


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "frontend").mkdir()
    (repo / "app" / "main.py").write_text("import os\n\ndef hello():\n    return 1\n")
    (repo / "app" / "other.py").write_text("x = 1\ny = 2\n")
    (repo / "frontend" / "index.js").write_text("console.log('hi')\n")
    (repo / "requirements.txt").write_text("fastapi==0.110.0\nuvicorn==0.29.0\n")
    (repo / "package.json").write_text(
        json.dumps({"name": "frontend", "dependencies": {"react": "^18.2.0"}})
    )
    return repo


def test_detect_languages_counts_files_and_loc(tmp_path):
    repo = make_repo(tmp_path)
    languages = detect_languages(repo)
    by_name = {entry["name"]: entry for entry in languages}
    assert by_name["python"]["file_count"] == 2
    assert by_name["python"]["loc"] == 6
    assert by_name["javascript"]["file_count"] == 1


def test_nested_git_discovery_prunes_ignored_dependency_trees(tmp_path):
    from aletheore.scanner.detect import _nested_git_roots

    repo = tmp_path / "repo"
    (repo / "node_modules" / "nested" / ".git").mkdir(parents=True)
    (repo / "node_modules" / "nested" / "package.py").write_text("x = 1\n")
    (repo / "app.py").write_text("x = 1\n")
    _nested_git_roots.cache_clear()

    assert _nested_git_roots(repo) == set()
    assert [entry["file_count"] for entry in detect_languages(repo) if entry["name"] == "python"] == [1]


def test_worktrees_dir_is_excluded_even_without_a_git_entry(tmp_path):
    # Real bug found via audit: a linked worktree whose .git file was
    # removed (e.g. a cloud-evicted or partially-removed `git worktree`) is
    # invisible to _nested_git_roots, which only recognizes a worktree by
    # finding its .git entry - confirmed on this project's own repo, where
    # .worktrees/review-740 has no .git at all and its orphaned source files
    # got scanned as live content, duplicating import-graph edges. Name-
    # based exclusion of .worktrees itself (not just the dynamic detector)
    # closes that gap regardless of whether .git is still there.
    from aletheore.scanner.detect import _nested_git_roots

    repo = tmp_path / "repo"
    (repo / ".worktrees" / "orphan").mkdir(parents=True)
    (repo / ".worktrees" / "orphan" / "app.py").write_text("import os\n")
    (repo / "app.py").write_text("import os\n")
    _nested_git_roots.cache_clear()

    languages = detect_languages(repo)
    by_name = {entry["name"]: entry for entry in languages}

    assert by_name["python"]["file_count"] == 1


def test_nested_git_discovery_still_finds_a_directory_style_clone_outside_ignored_dirs(tmp_path):
    """IGNORED_DIRS contains ".git" itself (so a found root's own .git
    internals aren't walked) - pruning dirnames against IGNORED_DIRS before
    checking whether ".git" is present would silently disable directory-
    style nested-clone detection everywhere, not just inside ignored dirs."""
    from aletheore.scanner.detect import _nested_git_roots

    repo = tmp_path / "repo"
    (repo / "vendor" / "some-lib" / ".git").mkdir(parents=True)
    (repo / "vendor" / "some-lib" / "lib.py").write_text("x = 1\n")
    (repo / "app.py").write_text("x = 1\n")
    _nested_git_roots.cache_clear()

    assert _nested_git_roots(repo) == {repo / "vendor" / "some-lib"}


def test_detect_languages_does_not_follow_symlinked_directories(tmp_path):
    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    (outside / "leaked.py").write_text("x = 1\n")
    symlink_or_skip(repo / "linked", outside, target_is_directory=True)
    (repo / "main.py").write_text("x = 1\n")

    python_entries = [entry for entry in detect_languages(repo) if entry["name"] == "python"]
    assert python_entries[0]["file_count"] == 1


def test_detect_languages_returns_a_sorted_list(tmp_path):
    # Built from _iter_source_files' raw filesystem-walk order, which is
    # filesystem-dependent (confirmed elsewhere in this file: the same repo
    # produces differently-ordered results on APFS vs ext4) - must sort its
    # own output by name rather than pass through walk order, the same fix
    # already applied to the other detectors below.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "z.go").write_text("package main\n")
    (repo / "a.py").write_text("x = 1\n")
    (repo / "m.rb").write_text("x = 1\n")

    languages = detect_languages(repo)

    names = [entry["name"] for entry in languages]
    assert names == sorted(names)
    assert names == ["go", "python", "ruby"]


def test_detect_languages_covers_every_module_graph_language(tmp_path):
    # detect_languages() used to keep its own, separately-maintained extension
    # mapping that fell out of sync with graph.py's - it silently reported zero
    # files for Rust, Java, Ruby, PHP, C, C++, and C# despite all of them being
    # fully supported by the module graph (found on a real scan: a C/C++-heavy
    # repo reported zero C or C++ in its language summary). It now reuses
    # graph.py's mapping directly, so anything the module graph supports must
    # show up here too.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.rs").write_text("fn main() {}\n")
    (repo / "Main.java").write_text("class Main {}\n")
    (repo / "app.rb").write_text("puts 1\n")
    (repo / "index.php").write_text("<?php echo 1; ?>\n")
    (repo / "main.c").write_text("int main() { return 0; }\n")
    (repo / "util.hpp").write_text("int add(int a, int b);\n")
    (repo / "Program.cs").write_text("class Program {}\n")

    languages = detect_languages(repo)
    by_name = {entry["name"]: entry for entry in languages}

    assert by_name["rust"]["file_count"] == 1
    assert by_name["java"]["file_count"] == 1
    assert by_name["ruby"]["file_count"] == 1
    assert by_name["php"]["file_count"] == 1
    assert by_name["c"]["file_count"] == 1
    assert by_name["cpp"]["file_count"] == 1
    assert by_name["csharp"]["file_count"] == 1


def test_detect_frameworks_reads_requirements_txt(tmp_path):
    repo = make_repo(tmp_path)
    frameworks = detect_frameworks(repo)
    names = {f["name"] for f in frameworks}
    assert "fastapi" in names
    fastapi_entry = next(f for f in frameworks if f["name"] == "fastapi")
    assert fastapi_entry["evidence"] == "requirements.txt:fastapi==0.110.0"


def test_detect_frameworks_reads_a_utf16_requirements_txt(tmp_path):
    (tmp_path / "requirements.txt").write_bytes("fastapi==0.110.0\r\n".encode("utf-16"))
    frameworks = detect_frameworks(tmp_path)
    assert [(f["name"], f["evidence"]) for f in frameworks] == [("fastapi", "requirements.txt:fastapi==0.110.0")]


def test_detect_frameworks_reads_package_json(tmp_path):
    repo = make_repo(tmp_path)
    frameworks = detect_frameworks(repo)
    names = {f["name"] for f in frameworks}
    assert "react" in names


def test_detect_frameworks_names_each_javascript_framework(tmp_path):
    packages = {
        "svelte": "svelte",
        "@angular/core": "angular",
        "nuxt": "nuxt",
        "@nestjs/core": "nestjs",
        "fastify": "fastify",
        "hono": "hono",
        "koa": "koa",
        "astro": "astro",
        "solid-js": "solidjs",
    }
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": dict.fromkeys(packages, "1.0.0")}))

    assert detect_frameworks(tmp_path) == [
        {"name": name, "evidence": f"package.json:{package}@1.0.0"} for package, name in packages.items()
    ]


def test_detect_frameworks_ignores_packages_that_only_contain_a_framework_name(tmp_path):
    lookalikes = ["fastify-plugin", "koa-router", "svelte-check", "@angular/cli", "@nestjs/common", "astro-icon"]
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": dict.fromkeys(lookalikes, "1.0.0")}))

    assert detect_frameworks(tmp_path) == []


def test_detect_frameworks_names_each_python_framework(tmp_path):
    frameworks = [
        "starlette", "sanic", "tornado", "litestar", "aiohttp",
        "quart", "bottle", "pyramid", "streamlit",
    ]
    (tmp_path / "requirements.txt").write_text("".join(f"{name}==1.0\n" for name in frameworks))

    assert detect_frameworks(tmp_path) == [
        {"name": name, "evidence": f"requirements.txt:{name}==1.0"} for name in frameworks
    ]


def test_detect_frameworks_normalizes_python_names_with_extras_and_constraints(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "Starlette[full]>=0.37\n"
        "AIOHTTP==3.9\n"
        "sanic~=23.12\n"
    )

    assert detect_frameworks(tmp_path) == [
        {"name": "starlette", "evidence": "requirements.txt:Starlette[full]>=0.37"},
        {"name": "aiohttp", "evidence": "requirements.txt:AIOHTTP==3.9"},
        {"name": "sanic", "evidence": "requirements.txt:sanic~=23.12"},
    ]


def test_detect_frameworks_ignores_python_plugins_that_only_contain_a_framework_name(tmp_path):
    lookalikes = ["pytest-aiohttp", "pytest_aiohttp", "aiohttp-cors", "pytest-sanic", "starlette-context"]
    (tmp_path / "requirements.txt").write_text("".join(f"{name}==1.0\n" for name in lookalikes))

    assert detect_frameworks(tmp_path) == []


def test_match_dependency_markers_matches_pip_and_npm():
    from aletheore.scanner.detect import _match_dependency_markers

    pip_lines = [("sqlalchemy", "sqlalchemy==2.0.0", "requirements.txt")]
    npm_lines = [("prisma", "Prisma@^5.0.0", "package.json")]
    matches = _match_dependency_markers(
        {"sqlalchemy": "sqlalchemy"}, {"prisma": "prisma"}, pip_lines, npm_lines
    )
    names = {m["name"] for m in matches}
    assert names == {"sqlalchemy", "prisma"}


def test_npm_manifest_above_old_config_cap_is_still_read(tmp_path):
    from aletheore.scanner.detect import _npm_dependencies

    manifest = tmp_path / "package.json"
    manifest.write_text(
        '{"name":"large-workspace","metadata":"'
        + "x" * (3 * 1024 * 1024)
        + '","dependencies":{"express":"5.0.0"}}',
        encoding="utf-8",
    )

    assert _npm_dependencies(tmp_path) == {"express": "5.0.0"}


def test_detect_build_tools_finds_dockerfile(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "Dockerfile").write_text("FROM python:3.11\n")
    tools = detect_build_tools(repo)
    names = {t["name"] for t in tools}
    assert "docker" in names


def test_detect_build_tools_finds_a_dockerfile_in_a_subdirectory(tmp_path):
    # Real bug found via audit: every marker was checked only at repo_path
    # itself, never recursively - a Dockerfile living in a subdirectory
    # (services/api/Dockerfile, the ordinary layout for any microservices/
    # monorepo project) was completely invisible, unlike
    # _detect_docker_compose_services, which already correctly searches
    # the whole pruned tree for docker-compose.yml.
    repo = make_repo(tmp_path)
    (repo / "services" / "api").mkdir(parents=True)
    (repo / "services" / "api" / "Dockerfile").write_text("FROM python:3.11\n")

    tools = detect_build_tools(repo)

    assert {"name": "docker", "evidence": "services/api/Dockerfile"} in tools


def test_detect_monorepo_detects_npm_workspaces(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "package.json").write_text(
        json.dumps({"name": "root", "workspaces": ["packages/*"]})
    )
    result = detect_monorepo(repo)
    assert result["detected"] is True
    assert result["workspaces"] == ["packages/*"]


def test_detect_monorepo_false_when_absent(tmp_path):
    repo = make_repo(tmp_path)
    result = detect_monorepo(repo)
    assert result["detected"] is False
    assert result["workspaces"] == []


def test_detect_languages_ignores_cache_dirs(tmp_path):
    repo = tmp_path / "repo"
    cache = repo / ".mypy_cache" / "3.12"
    cache.mkdir(parents=True)
    for i in range(50):
        (cache / f"mod{i}.json").write_text("{}")
    (repo / "main.py").write_text("x = 1\n")
    languages = detect_languages(repo)
    by_name = {entry["name"]: entry for entry in languages}
    assert by_name["python"]["file_count"] == 1


def test_detect_languages_ignores_repowise_cache_dir(tmp_path):
    # .repowise is Repowise's own index/cache directory - no .git of its own
    # (so the nested-git-worktree detector never catches it), gitignored by
    # convention, never project source. Already flagged as a known gap in
    # _exclusions.py's own comment (the secrets/static-analysis scanners
    # exclude it, but language detection's IGNORED_DIRS never did).
    repo = tmp_path / "repo"
    cache = repo / ".repowise" / "index"
    cache.mkdir(parents=True)
    (cache / "cached_module.py").write_text("x = 1\n")
    (repo / "main.py").write_text("x = 1\n")
    languages = detect_languages(repo)
    by_name = {entry["name"]: entry for entry in languages}
    assert by_name["python"]["file_count"] == 1


def test_detect_languages_ignores_nested_git_worktree(tmp_path):
    # A linked git worktree (`git worktree add`) is a directory containing its own
    # `.git` file (not a directory - that's what distinguishes it from a submodule
    # checked out the classic way, but both are "a separate git working tree" for
    # this purpose) pointing back at the main repo's `.git/worktrees/<name>`. It can
    # be named anything - unlike cache dirs, there's no fixed name to add to
    # IGNORED_DIRS. Found on a real scan: a repo with a worktree at
    # `.claude/worktrees/<name>/` double-counted every file in it.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    worktree = repo / "some-custom-worktree-name"
    worktree.mkdir()
    (worktree / ".git").write_text("gitdir: /elsewhere/.git/worktrees/some-custom-worktree-name\n")
    (worktree / "main.py").write_text("x = 1\ny = 2\n")

    languages = detect_languages(repo)
    by_name = {entry["name"]: entry for entry in languages}
    assert by_name["python"]["file_count"] == 1


def test_detect_languages_does_not_follow_a_symlinked_file_outside_the_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "outside.py").write_text("x = 1\n")
    symlink_or_skip(repo / "linked.py", tmp_path / "outside.py")
    (repo / "main.py").write_text("x = 1\n")

    languages = detect_languages(repo)
    by_name = {entry["name"]: entry for entry in languages}
    assert by_name["python"]["file_count"] == 1


def test_detect_languages_does_not_descend_into_a_symlinked_directory_outside_the_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "module.py").write_text("x = 1\n")
    symlink_or_skip(repo / "linked_dir", tmp_path / "outside")
    (repo / "main.py").write_text("x = 1\n")

    languages = detect_languages(repo)
    by_name = {entry["name"]: entry for entry in languages}
    assert by_name["python"]["file_count"] == 1


def _write(root, files):
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def test_dependencies_of_every_package_in_a_monorepo_are_read(tmp_path):
    _write(tmp_path, {
        "backend/requirements.txt": "django==4.2\nopenai==1.0\n",
        "services/api/pyproject.toml": '[project]\nname = "api"\ndependencies = ["fastapi>=0.110", "sqlalchemy>=2"]\n',
        "apps/web/package.json": '{"dependencies": {"react": "18.2.0", "@prisma/client": "5.0.0"}}',
    })
    assert detect_frameworks(tmp_path) == [
        {"name": "django", "evidence": "backend/requirements.txt:django==4.2"},
        {"name": "fastapi", "evidence": "services/api/pyproject.toml:fastapi>=0.110"},
        {"name": "react", "evidence": "apps/web/package.json:react@18.2.0"},
    ]
    assert [p["name"] for p in detect_ai_usage(tmp_path)["providers"]] == ["openai"]
    assert {o["name"] for o in detect_database(tmp_path)["orm_frameworks"]} == {"django-orm", "sqlalchemy", "prisma"}


def test_a_framework_used_by_many_packages_is_listed_once_at_the_shallowest(tmp_path):
    _write(tmp_path, {
        "package.json": '{"dependencies": {"react": "18.0.0"}}',
        "apps/a/package.json": '{"dependencies": {"react": "17.0.0", "vue": "3.0.0"}}',
        "apps/b/package.json": '{"dependencies": {"react": "17.0.0", "vue": "3.1.0"}}',
    })
    assert detect_frameworks(tmp_path) == [
        {"name": "react", "evidence": "package.json:react@18.0.0"},
        {"name": "vue", "evidence": "apps/a/package.json:vue@3.0.0"},
    ]


def test_dependencies_of_examples_tests_and_installed_packages_are_not_the_projects(tmp_path):
    _write(tmp_path, {
        "requirements.txt": "flask==3.0\n",
        "examples/chat/requirements.txt": "django==4.2\n",
        "tests/app/package.json": '{"dependencies": {"vue": "3.0.0"}}',
        "docs/requirements.txt": "fastapi\n",
        "web/node_modules/x/package.json": '{"dependencies": {"express": "4.0.0"}}',
        "vendor/lib/package.json": '{"dependencies": {"next": "14.0.0"}}',
    })
    assert [f["name"] for f in detect_frameworks(tmp_path)] == ["flask"]


def test_detect_ai_usage_finds_a_provider_in_requirements_txt(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("openai==1.30.0\nrequests==2.31.0\n")

    result = detect_ai_usage(repo)

    names = {p["name"] for p in result["providers"]}
    assert "openai" in names
    entry = next(p for p in result["providers"] if p["name"] == "openai")
    assert entry["evidence"] == "requirements.txt:openai==1.30.0"


def test_detect_ai_usage_finds_orchestration_and_vector_store(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("langchain==0.2.0\nchromadb==0.5.0\n")

    result = detect_ai_usage(repo)

    assert {p["name"] for p in result["orchestration"]} == {"langchain"}
    assert {p["name"] for p in result["vector_stores"]} == {"chromadb"}


def test_detect_ai_usage_finds_local_inference_and_mcp(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("transformers==4.40.0\nmcp==1.0.0\n")

    result = detect_ai_usage(repo)

    assert {p["name"] for p in result["local_inference"]} == {"transformers"}
    assert {p["name"] for p in result["mcp"]} == {"mcp"}


def test_detect_ai_usage_reads_package_json(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text(
        json.dumps(
            {
                "dependencies": {
                    "@anthropic-ai/sdk": "^0.20.0",
                    "@modelcontextprotocol/sdk": "^1.0.0",
                }
            }
        )
    )

    result = detect_ai_usage(repo)

    assert {p["name"] for p in result["providers"]} == {"@anthropic-ai/sdk"}
    assert {p["name"] for p in result["mcp"]} == {"@modelcontextprotocol/sdk"}


def test_detect_ai_usage_finds_more_javascript_ai_packages(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text(
        json.dumps(
            {
                "dependencies": {
                    "@google/genai": "^1.0.0",
                    "@mistralai/mistralai": "^1.0.0",
                    "cohere-ai": "^7.0.0",
                    "groq-sdk": "^0.5.0",
                    "ai": "^4.0.0",
                    "@langchain/core": "^0.3.0",
                    "@pinecone-database/pinecone": "^3.0.0",
                    "chromadb": "^1.8.0",
                    "ollama": "^0.5.0",
                }
            }
        )
    )

    result = detect_ai_usage(repo)

    assert {p["name"] for p in result["providers"]} == {
        "@google/genai", "@mistralai/mistralai", "cohere-ai", "groq-sdk",
    }
    assert {p["name"] for p in result["orchestration"]} == {"ai", "@langchain/core"}
    assert {p["name"] for p in result["vector_stores"]} == {"@pinecone-database/pinecone", "chromadb"}
    assert {p["name"] for p in result["local_inference"]} == {"ollama"}
    ai = next(p for p in result["orchestration"] if p["name"] == "ai")
    assert ai["evidence"] == "package.json:ai@^4.0.0"


def test_detect_ai_usage_matches_ai_only_as_the_whole_package_name(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text(
        json.dumps(
            {"dependencies": {"ai-sdk-foo": "1.0.0", "@scope/ai": "1.0.0", "openai-edge": "1.0.0", "ollama-ai-provider": "1.0.0"}}
        )
    )

    result = detect_ai_usage(repo)

    assert result["providers"] == []
    assert result["orchestration"] == []
    assert result["local_inference"] == []


def test_detect_ai_usage_empty_lists_when_nothing_matches(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("requests==2.31.0\n")

    result = detect_ai_usage(repo)

    assert result == {
        "providers": [],
        "orchestration": [],
        "vector_stores": [],
        "local_inference": [],
        "mcp": [],
    }


def test_detect_policy_docs_finds_multiple_file_markers(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "LICENSE").write_text("MIT")
    (repo / "SECURITY.md").write_text("# Security Policy\n")
    (repo / "README.md").write_text("# My Project\n")

    result = detect_policy_docs(repo)

    names = {d["name"] for d in result}
    assert names == {"license", "security_policy", "readme"}
    license_entry = next(d for d in result if d["name"] == "license")
    assert license_entry["evidence"] == "LICENSE"


def test_detect_policy_docs_detects_directory_markers(tmp_path):
    repo = tmp_path / "repo"
    (repo / "docs" / "security").mkdir(parents=True)

    result = detect_policy_docs(repo)

    assert any(
        d["name"] == "security_policy" and d["evidence"] == "docs/security" for d in result
    )


def test_detect_policy_docs_empty_when_nothing_present(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    result = detect_policy_docs(repo)

    assert result == []


@pytest.mark.parametrize(
    ("rel_path", "expected_category"),
    [
        (".github/SECURITY.md", "security_policy"),
        ("docs/SECURITY.md", "security_policy"),
        (".github/CONTRIBUTING.md", "contributing_guide"),
        ("docs/CONTRIBUTING.md", "contributing_guide"),
        (".github/CODE_OF_CONDUCT.md", "code_of_conduct"),
        ("docs/CODE_OF_CONDUCT.md", "code_of_conduct"),
        (".github/GOVERNANCE.md", "governance_policy"),
        ("docs/GOVERNANCE.md", "governance_policy"),
        ("LICENSE.txt", "license"),
        ("LICENSE.rst", "license"),
        ("COPYING", "license"),
        ("COPYING.md", "license"),
        ("COPYING.txt", "license"),
        ("README.rst", "readme"),
        ("README.txt", "readme"),
        ("README", "readme"),
    ],
)
def test_detect_policy_docs_finds_github_docs_and_alternate_extensions(
    tmp_path, rel_path, expected_category
):
    repo = tmp_path / "repo"
    target = repo / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("policy content\n")

    assert detect_policy_docs(repo) == [{"name": expected_category, "evidence": rel_path}]


def test_detect_policy_docs_reports_each_policy_category_once(tmp_path):
    repo = tmp_path / "repo"
    _write(
        repo,
        {
            "SECURITY.md": "# Security\n",
            ".github/SECURITY.md": "# Security in .github\n",
            "docs/SECURITY.md": "# Security in docs\n",
            ".github/CONTRIBUTING.md": "# Contributing in .github\n",
            "docs/CONTRIBUTING.md": "# Contributing in docs\n",
            "LICENSE": "MIT\n",
            "LICENSE.txt": "MIT\n",
            "COPYING": "GPL\n",
            "README.md": "# Readme\n",
            "README.rst": "Readme\n",
        },
    )
    (repo / "docs" / "security").mkdir(parents=True, exist_ok=True)

    result = detect_policy_docs(repo)

    assert result == [
        {"name": "license", "evidence": "LICENSE"},
        {"name": "readme", "evidence": "README.md"},
        {"name": "security_policy", "evidence": "SECURITY.md"},
        {"name": "contributing_guide", "evidence": ".github/CONTRIBUTING.md"},
    ]


def test_detect_policy_docs_ignores_directories_named_like_file_markers(tmp_path):
    repo = tmp_path / "repo"
    (repo / "LICENSE").mkdir(parents=True)
    (repo / "LICENSE.md").write_text("MIT\n")
    (repo / "README").mkdir()
    (repo / "COPYING").mkdir()

    assert detect_policy_docs(repo) == [{"name": "license", "evidence": "LICENSE.md"}]


def test_detect_policy_docs_ignores_empty_file_named_directory_with_no_fallback(tmp_path):
    repo = tmp_path / "repo"
    (repo / "COPYING").mkdir(parents=True)

    assert detect_policy_docs(repo) == []


def test_detect_frameworks_reads_pyproject_pep621_dependencies(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        '[project]\ndependencies = ["fastapi>=0.110.0,<0.136.3"]\n'
    )
    frameworks = detect_frameworks(repo)
    names = {f["name"] for f in frameworks}
    assert "fastapi" in names
    entry = next(f for f in frameworks if f["name"] == "fastapi")
    assert entry["evidence"] == "pyproject.toml:fastapi>=0.110.0,<0.136.3"


def test_detect_frameworks_reads_pep621_dependency_for_new_framework(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies = ["Litestar>=2.0"]\n'
    )

    assert detect_frameworks(tmp_path) == [
        {"name": "litestar", "evidence": "pyproject.toml:Litestar>=2.0"}
    ]


def test_detect_frameworks_reads_poetry_dependency_for_new_framework(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[tool.poetry.dependencies]\n'
        'python = "^3.11"\n'
        'streamlit = "^1.30.0"\n'
    )

    assert detect_frameworks(tmp_path) == [
        {"name": "streamlit", "evidence": "pyproject.toml:streamlit ^1.30.0"}
    ]


def test_detect_ai_usage_reads_pyproject_poetry_dependencies(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        '[tool.poetry.dependencies]\n'
        'python = "^3.11"\n'
        'openai = {version = "^1.30.0", extras = ["embeddings"]}\n'
    )
    result = detect_ai_usage(repo)
    names = {p["name"] for p in result["providers"]}
    assert "openai" in names
    entry = next(p for p in result["providers"] if p["name"] == "openai")
    assert entry["evidence"] == "pyproject.toml:openai ^1.30.0"
    assert not any(p["name"] == "python" for p in result["providers"])


def test_detect_frameworks_still_reads_requirements_txt_with_correct_source(tmp_path):
    repo = make_repo(tmp_path)
    frameworks = detect_frameworks(repo)
    entry = next(f for f in frameworks if f["name"] == "fastapi")
    assert entry["evidence"] == "requirements.txt:fastapi==0.110.0"


def test_detect_database_finds_orm_in_requirements_txt(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("sqlalchemy==2.0.0\n")

    result = detect_database(repo)

    names = {p["name"] for p in result["orm_frameworks"]}
    assert "sqlalchemy" in names


def test_detect_database_finds_orm_in_package_json(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text(json.dumps({"dependencies": {"prisma": "^5.0.0"}}))

    result = detect_database(repo)

    names = {p["name"] for p in result["orm_frameworks"]}
    assert "prisma" in names


def test_detect_database_finds_generic_migrations_directory(tmp_path):
    repo = tmp_path / "repo"
    migrations = repo / "migrations"
    migrations.mkdir(parents=True)
    for extension in (".py", ".sql", ".js", ".ts", ".rb"):
        (migrations / f"001_initial{extension}").write_text("migration\n")
    (migrations / "README.md").write_text("not a migration\n")

    result = detect_database(repo)

    assert result["migration_directories"] == [{"path": "migrations", "file_count": 5}]


def test_detect_database_finds_case_insensitive_dotnet_migrations_directory(tmp_path):
    repo = tmp_path / "repo"
    migrations = repo / "Migrations"
    migrations.mkdir(parents=True)
    (migrations / "20240101_Init.cs").write_text("public class Init {}\n")
    result = detect_database(repo)
    assert result["migration_directories"] == [
        {"path": "Migrations", "file_count": 1}
    ]

def test_detect_database_counts_php_migrations(tmp_path):
    repo = tmp_path / "repo"
    migrations = repo / "database" / "migrations"
    migrations.mkdir(parents=True)
    (migrations / "2024_01_01_create_users_table.php").write_text("<?php\n")
    result = detect_database(repo)
    assert result["migration_directories"] == [
        {"path": "database/migrations", "file_count": 1}
    ]


def test_detect_database_counts_uppercase_php_and_cs_migrations(tmp_path):
    repo = tmp_path / "repo"
    migrations = repo / "MIGRATIONS"
    migrations.mkdir(parents=True)
    (migrations / "2024_01_01_create_users_table.PHP").write_text("<?php\n")
    (migrations / "20240101_Init.CS").write_text("public class Init {}\n")

    result = detect_database(repo)

    assert result["migration_directories"] == [
        {"path": "MIGRATIONS", "file_count": 2}
    ]


def test_detect_drizzle_migrations_and_extract_schema_with_config(tmp_path):
    from aletheore.schema_map import extract_schema
    repo = tmp_path / "repo"
    drizzle = repo / "drizzle"
    drizzle.mkdir(parents=True)
    (repo / "drizzle.config.ts").write_text("export default {};\n")
    (drizzle / "0000_init.sql").write_text(
        'CREATE TABLE "users" ("id" serial PRIMARY KEY NOT NULL, "email" text NOT NULL);'
    )
    dirs = detect_database(repo)["migration_directories"]
    assert dirs == [{"path": "drizzle", "file_count": 1}]
    schema = extract_schema(repo, [item["path"] for item in dirs])
    assert [table["name"] for table in schema["tables"]] == ["users"]
    assert [column["name"] for column in schema["tables"][0]["columns"]] == ["id", "email"]


def test_detect_drizzle_migrations_with_dependency_in_nested_project(tmp_path):
    repo = tmp_path / "repo"
    project = repo / "packages" / "app"
    drizzle = project / "drizzle"
    drizzle.mkdir(parents=True)
    (project / "package.json").write_text(json.dumps({"devDependencies": {"drizzle-kit": "^1.0"}}))
    (drizzle / "0000_init.sql").write_text("CREATE TABLE users (id INT);")
    assert detect_database(repo)["migration_directories"] == [
        {"path": "packages/app/drizzle", "file_count": 1}
    ]


def test_detect_drizzle_migrations_with_orm_dependency_and_relative_repo_path(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    drizzle = repo / "drizzle"
    drizzle.mkdir(parents=True)
    (repo / "package.json").write_text(json.dumps({"dependencies": {"drizzle-orm": "^1.0"}}))
    (drizzle / "0000_init.sql").write_text("CREATE TABLE users (id INT);")
    monkeypatch.chdir(tmp_path)
    assert detect_database(Path("repo"))["migration_directories"] == [
        {"path": "drizzle", "file_count": 1}
    ]


def test_ignore_unrelated_drizzle_directory_without_marker(tmp_path):
    repo = tmp_path / "repo"
    drizzle = repo / "drizzle"
    drizzle.mkdir(parents=True)
    (drizzle / "0000_init.sql").write_text("CREATE TABLE users (id INT);")
    assert detect_database(repo)["migration_directories"] == []


def test_detect_database_finds_flyway_style_singular_migration_directory(tmp_path):
    """Found via real-repo stress testing (killbill, a real Java/Flyway
    billing platform): "migration" (singular) is Flyway's own documented
    default convention (src/main/resources/db/migration,
    V<version>__<description>.sql) - without it, migration_directories
    came back empty for a real Flyway project, so schema_map.extract_schema
    was never even invoked with the right path."""
    repo = tmp_path / "repo"
    migration = repo / "src" / "main" / "resources" / "db" / "migration"
    migration.mkdir(parents=True)
    (migration / "V1__initial.sql").write_text("CREATE TABLE x (id INT);\n")
    (migration / "V2__add_column.sql").write_text("ALTER TABLE x ADD y INT;\n")

    result = detect_database(repo)

    assert result["migration_directories"] == [
        {"path": "src/main/resources/db/migration", "file_count": 2}
    ]


def test_detect_database_finds_nested_django_style_migrations(tmp_path):
    repo = tmp_path / "repo"
    migrations = repo / "app" / "migrations"
    migrations.mkdir(parents=True)
    (migrations / "0001_initial.py").write_text("class Migration:\n    pass\n")

    result = detect_database(repo)

    assert result["migration_directories"] == [{"path": "app/migrations", "file_count": 1}]


def test_detect_database_finds_alembic_versions(tmp_path):
    repo = tmp_path / "repo"
    versions = repo / "alembic" / "versions"
    versions.mkdir(parents=True)
    (versions / "abc123_initial.py").write_text(
        "revision = 'abc123'\ndown_revision = None\n\ndef upgrade():\n    pass\n"
    )
    (versions / "def456_add_index.py").write_text(
        "revision = 'def456'\ndown_revision = 'abc123'\n\ndef upgrade():\n    pass\n"
    )

    result = detect_database(repo)

    assert {"path": "alembic/versions", "file_count": 2} in result["migration_directories"]


def test_detect_database_finds_renamed_alembic_versions_directory(tmp_path):
    """Found via real-repo stress testing (Apache Superset, a large,
    well-known real repo): Alembic's own generator names the migrations
    directory "alembic" by default, but real projects commonly rename it
    - Superset uses migrations/versions, not alembic/versions. "versions"
    is genuinely Alembic's fixed subdirectory name regardless of what its
    parent is called, so any directory literally named "versions" is now
    a candidate, content-verified (a real down_revision assignment) so an
    unrelated "versions" directory doesn't false-positive."""
    repo = tmp_path / "repo"
    versions = repo / "superset" / "migrations" / "versions"
    versions.mkdir(parents=True)
    (versions / "abc123_initial.py").write_text(
        "revision = 'abc123'\ndown_revision = None\n\ndef upgrade():\n    pass\n"
    )

    result = detect_database(repo)

    assert {"path": "superset/migrations/versions", "file_count": 1} in result["migration_directories"]


def test_detect_database_ignores_unrelated_versions_directory(tmp_path):
    repo = tmp_path / "repo"
    versions = repo / "api" / "versions"
    versions.mkdir(parents=True)
    (versions / "v1.py").write_text("VERSION = '1.0'\n")

    result = detect_database(repo)

    assert not any(d["path"] == "api/versions" for d in result["migration_directories"])


def test_detect_database_finds_rails_style_migrate_dir(tmp_path):
    repo = tmp_path / "repo"
    migrate = repo / "db" / "migrate"
    migrate.mkdir(parents=True)
    (migrate / "20260101000000_create_users.rb").write_text("class CreateUsers; end\n")

    result = detect_database(repo)

    assert {"path": "db/migrate", "file_count": 1} in result["migration_directories"]


def test_detect_database_ignores_migrations_dir_inside_node_modules(tmp_path):
    repo = tmp_path / "repo"
    vendored = repo / "node_modules" / "some-orm" / "migrations"
    vendored.mkdir(parents=True)
    (vendored / "001.js").write_text("module.exports = {};\n")

    result = detect_database(repo)

    assert result["migration_directories"] == []


def test_detect_database_finds_prisma_schema_file(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "prisma").mkdir()
    (repo / "prisma" / "schema.prisma").write_text("datasource db {}\n")

    result = detect_database(repo)

    assert result["schema_files"] == ["prisma/schema.prisma"]


def test_detect_database_returns_empty_when_nothing_present(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    result = detect_database(repo)

    assert result == {"orm_frameworks": [], "migration_directories": [], "schema_files": []}


def test_detect_docker_compose_services_finds_real_services(tmp_path):
    from aletheore.scanner.detect import _detect_docker_compose_services

    repo = tmp_path / "repo"
    repo.mkdir()
    compose = {
        "services": {
            "app-server": {"build": "."},
            "postgres": {"image": "postgres:16"},
        },
        "volumes": {"data": None},
    }
    (repo / "docker-compose.yml").write_text(yaml.dump(compose))

    result = _detect_docker_compose_services(repo)

    assert result == [{"file": "docker-compose.yml", "services": ["app-server", "postgres"]}]


def test_detect_docker_compose_services_finds_a_compose_file_in_a_subdirectory(tmp_path):
    from aletheore.scanner.detect import _detect_docker_compose_services

    repo = tmp_path / "repo"
    service_dir = repo / "backend-service"
    service_dir.mkdir(parents=True)
    compose = {"services": {"web": {"image": "nginx"}}}
    (service_dir / "docker-compose.yml").write_text(yaml.dump(compose))

    result = _detect_docker_compose_services(repo)

    assert result == [{"file": "backend-service/docker-compose.yml", "services": ["web"]}]


def test_detect_docker_compose_services_returns_empty_when_no_compose_file(tmp_path):
    from aletheore.scanner.detect import _detect_docker_compose_services

    repo = tmp_path / "repo"
    repo.mkdir()

    assert _detect_docker_compose_services(repo) == []


def test_detect_docker_compose_services_skips_malformed_yaml(tmp_path):
    from aletheore.scanner.detect import _detect_docker_compose_services

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "docker-compose.yml").write_text("services:\n  app: [unterminated\n")

    assert _detect_docker_compose_services(repo) == []


def test_detect_docker_compose_services_ignores_node_modules(tmp_path):
    from aletheore.scanner.detect import _detect_docker_compose_services

    repo = tmp_path / "repo"
    vendored = repo / "node_modules" / "some-pkg"
    vendored.mkdir(parents=True)
    (vendored / "docker-compose.yml").write_text(yaml.dump({"services": {"x": {}}}))

    assert _detect_docker_compose_services(repo) == []


def test_detect_kubernetes_manifests_finds_a_real_deployment(tmp_path):
    from aletheore.scanner.detect import _detect_kubernetes_manifests

    repo = tmp_path / "repo"
    k8s = repo / "k8s"
    k8s.mkdir(parents=True)
    manifest = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": "web"},
    }
    (k8s / "deployment.yaml").write_text(yaml.dump(manifest))

    result = _detect_kubernetes_manifests(repo)

    assert result == ["k8s/deployment.yaml"]


def test_detect_kubernetes_manifests_ignores_non_k8s_yaml(tmp_path):
    from aletheore.scanner.detect import _detect_kubernetes_manifests

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.yaml").write_text(yaml.dump({"some_setting": True}))

    assert _detect_kubernetes_manifests(repo) == []


def test_detect_kubernetes_manifests_ignores_node_modules(tmp_path):
    from aletheore.scanner.detect import _detect_kubernetes_manifests

    repo = tmp_path / "repo"
    vendored = repo / "node_modules" / "some-pkg"
    vendored.mkdir(parents=True)
    manifest = {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "x"}}
    (vendored / "service.yaml").write_text(yaml.dump(manifest))

    assert _detect_kubernetes_manifests(repo) == []


def test_detect_terraform_files_finds_tf_files(tmp_path):
    from aletheore.scanner.detect import _detect_terraform_files

    repo = tmp_path / "repo"
    terraform = repo / "terraform"
    terraform.mkdir(parents=True)
    (terraform / "main.tf").write_text('resource "aws_instance" "web" {}\n')

    result = _detect_terraform_files(repo)

    assert result == ["terraform/main.tf"]


def test_detect_helm_charts_finds_chart_yaml(tmp_path):
    from aletheore.scanner.detect import _detect_helm_charts

    repo = tmp_path / "repo"
    chart_dir = repo / "charts" / "myapp"
    chart_dir.mkdir(parents=True)
    (chart_dir / "Chart.yaml").write_text("apiVersion: v2\nname: myapp\nversion: 0.1.0\n")

    result = _detect_helm_charts(repo)

    assert result == ["charts/myapp/Chart.yaml"]


def test_detect_terraform_files_returns_a_sorted_list(tmp_path):
    # rglob traversal order is filesystem-dependent (confirmed: the same
    # repo produced differently-ordered results on APFS vs ext4) - the
    # detector must sort its own output rather than pass through whatever
    # order the OS happens to return.
    from aletheore.scanner.detect import _detect_terraform_files

    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("zulu", "delta", "mike", "alpha"):
        (repo / f"{name}.tf").write_text('resource "x" "y" {}\n')

    result = _detect_terraform_files(repo)

    assert result == sorted(result)
    assert result == ["alpha.tf", "delta.tf", "mike.tf", "zulu.tf"]


def test_detect_helm_charts_returns_a_sorted_list(tmp_path):
    from aletheore.scanner.detect import _detect_helm_charts

    repo = tmp_path / "repo"
    for name in ("zulu", "alpha", "mike"):
        chart_dir = repo / "charts" / name
        chart_dir.mkdir(parents=True)
        (chart_dir / "Chart.yaml").write_text("apiVersion: v2\nname: x\nversion: 0.1.0\n")

    result = _detect_helm_charts(repo)

    assert result == sorted(result)
    assert result == [
        "charts/alpha/Chart.yaml",
        "charts/mike/Chart.yaml",
        "charts/zulu/Chart.yaml",
    ]


def test_detect_declared_env_vars_orders_by_source_but_preserves_line_order_within_it(tmp_path):
    # ENV_FILE_MARKERS are exact filenames (".env.example", etc.), not
    # globs - each source here lives in its own subdirectory so two
    # differently-named markers can still be told apart by path.
    from aletheore.scanner.detect import _detect_declared_env_vars

    repo = tmp_path / "repo"
    (repo / "zulu").mkdir(parents=True)
    (repo / "zulu" / ".env.example").write_text("SECOND=1\nFIRST=2\n")
    (repo / "alpha").mkdir(parents=True)
    (repo / "alpha" / ".env.sample").write_text("FOURTH=3\nTHIRD=4\n")

    result = _detect_declared_env_vars(repo)

    assert result == [
        {"name": "FOURTH", "source": "alpha/.env.sample"},
        {"name": "THIRD", "source": "alpha/.env.sample"},
        {"name": "SECOND", "source": "zulu/.env.example"},
        {"name": "FIRST", "source": "zulu/.env.example"},
    ]


def test_detect_infrastructure_categories_return_empty_when_nothing_present(tmp_path):
    from aletheore.scanner.detect import (
        _detect_helm_charts,
        _detect_kubernetes_manifests,
        _detect_terraform_files,
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    assert _detect_kubernetes_manifests(repo) == []
    assert _detect_terraform_files(repo) == []
    assert _detect_helm_charts(repo) == []


def test_detect_declared_env_vars_reads_names_only_never_values(tmp_path):
    from aletheore.scanner.detect import _detect_declared_env_vars

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env.example").write_text(
        "DATABASE_URL=postgresql://user:supersecretpassword@host/db\n"
        "# a comment\n"
        "\n"
        "API_KEY=\n"
    )

    result = _detect_declared_env_vars(repo)

    assert result == [
        {"name": "DATABASE_URL", "source": ".env.example"},
        {"name": "API_KEY", "source": ".env.example"},
    ]
    assert "supersecretpassword" not in str(result)


def test_detect_declared_env_vars_reads_multiple_marker_filenames(tmp_path):
    from aletheore.scanner.detect import _detect_declared_env_vars

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env.sample").write_text("FOO=bar\n")

    result = _detect_declared_env_vars(repo)

    assert result == [{"name": "FOO", "source": ".env.sample"}]


def test_detect_declared_env_vars_returns_empty_when_no_env_files(tmp_path):
    from aletheore.scanner.detect import _detect_declared_env_vars

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    assert _detect_declared_env_vars(repo) == []


def test_detect_declared_env_vars_reads_symfonys_env_dist_convention(tmp_path):
    # Real bug found via audit: .env.dist is Symfony's own canonical
    # convention (PHP is one of the 12 languages this scanner otherwise
    # fully supports), missing from ENV_FILE_MARKERS entirely.
    from aletheore.scanner.detect import _detect_declared_env_vars

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env.dist").write_text("DATABASE_URL=\n")

    result = _detect_declared_env_vars(repo)

    assert result == [{"name": "DATABASE_URL", "source": ".env.dist"}]


def test_detect_infrastructure_combines_all_categories(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "docker-compose.yml").write_text(yaml.dump({"services": {"web": {"image": "nginx"}}}))
    (repo / "main.tf").write_text('resource "aws_instance" "x" {}\n')

    result = detect_infrastructure(repo)

    assert result["docker_compose_services"] == [{"file": "docker-compose.yml", "services": ["web"]}]
    assert result["terraform_files"] == ["main.tf"]
    assert result["kubernetes_manifests"] == []
    assert result["helm_charts"] == []


def test_detect_environment_variables_wraps_declared_list(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env.example").write_text("FOO=bar\n")

    result = detect_environment_variables(repo)

    assert result == {
        "declared": [{"name": "FOO", "source": ".env.example"}],
        "used": [],
        "undeclared": [],
        "unused": [{"name": "FOO", "source": ".env.example"}],
    }


def test_detect_environment_variable_reads_in_all_supported_languages(tmp_path):
    from aletheore.scanner.detect import detect_environment_variables

    repo = tmp_path / "repo"
    repo.mkdir()
    fixtures = {
        "python.py": 'value = os.getenv("ENV_PYTHON")\n',
        "javascript.js": "const value = process.env.ENV_JAVASCRIPT;\n",
        "javascript-module.mjs": "const value = process.env.ENV_JAVASCRIPT_MJS;\n",
        "javascript-commonjs.cjs": 'const value = process.env["ENV_JAVASCRIPT_CJS"];\n',
        "typescript.ts": 'const value = process.env["ENV_TYPESCRIPT"];\n',
        "typescript-module.mts": "const value = process.env.ENV_TYPESCRIPT_MTS;\n",
        "typescript-commonjs.cts": 'const value = process.env["ENV_TYPESCRIPT_CTS"];\n',
        "go.go": 'value := os.Getenv("ENV_GO")\n',
        "rust.rs": 'let value = std::env::var("ENV_RUST");\n',
        "java.java": 'class A { String value = System.getenv("ENV_JAVA"); }\n',
        "kotlin.kt": 'val value = System.getenv("ENV_KOTLIN")\n',
        "ruby.rb": 'value = ENV["ENV_RUBY"]\n',
        "php.php": '<?php $value = getenv("ENV_PHP");\n',
        "c.c": 'const char *value = getenv("ENV_C");\n',
        "cpp.cpp": 'auto value = getenv("ENV_CPP");\n',
        "csharp.cs": 'var value = Environment.GetEnvironmentVariable("ENV_CSHARP");\n',
        "swift.swift": 'let value = ProcessInfo.processInfo.environment["ENV_SWIFT"]\n',
    }
    for name, content in fixtures.items():
        (repo / name).write_text(content, encoding="utf-8")

    result = detect_environment_variables(repo)

    assert result["declared"] == []
    assert [entry["name"] for entry in result["used"]] == sorted(
        f"ENV_{language}" for language in (
            "PYTHON", "JAVASCRIPT", "JAVASCRIPT_MJS", "JAVASCRIPT_CJS",
            "TYPESCRIPT", "TYPESCRIPT_MTS", "TYPESCRIPT_CTS", "GO", "RUST", "JAVA", "KOTLIN",
            "RUBY", "PHP", "C", "CPP", "CSHARP", "SWIFT",
        )
    )
    assert result["undeclared"] == result["used"]
    assert result["unused"] == []


def test_detect_environment_variable_reads_large_files_and_skips_symlinks(tmp_path):
    from aletheore.scanner.detect import detect_environment_variables

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "large.py").write_bytes(b"#" + b"x" * (2 * 1024 * 1024) + b'\nos.getenv("FOUND_LATE")\n')
    outside = tmp_path / "outside.py"
    outside.write_text('os.getenv("OUTSIDE_REPO")\n', encoding="utf-8")
    try:
        (repo / "linked.py").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable")

    result = detect_environment_variables(repo)

    assert result["used"] == [{"name": "FOUND_LATE", "source": "large.py"}]
    assert result["undeclared"] == result["used"]


def test_environment_variable_scanner_streams_declarations_and_maps_source_reads(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    env_file = repo / ".env.example"
    env_file.write_text("# " + ("padding " * 100_000) + "\nDECLARED_TOKEN=value\n", encoding="utf-8")
    source_file = repo / "large.py"
    source_file.write_text("# " + ("padding " * 100_000) + '\nos.getenv("FOUND_LATE")\n', encoding="utf-8")
    original_open = Path.open

    class NoUnboundedRead:
        def __init__(self, stream):
            self.stream = stream

        def read(self, size=-1):
            if size < 0:
                raise AssertionError("scanner must not copy the complete file into memory")
            return self.stream.read(size)

        def __enter__(self):
            self.stream.__enter__()
            return self

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

        def __iter__(self):
            return iter(self.stream)

        def __getattr__(self, name):
            return getattr(self.stream, name)

    def guarded_open(path, *args, **kwargs):
        stream = original_open(path, *args, **kwargs)
        if path in {env_file, source_file}:
            return NoUnboundedRead(stream)
        return stream

    monkeypatch.setattr(Path, "open", guarded_open)

    result = detect_environment_variables(repo)

    assert result["declared"] == [{"name": "DECLARED_TOKEN", "source": ".env.example"}]
    assert result["used"] == [{"name": "FOUND_LATE", "source": "large.py"}]


def test_detect_environment_variable_declarations_from_deploy_and_docs(tmp_path):
    from aletheore.scanner.detect import detect_environment_variables

    repo = tmp_path / "repo"
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / "deploy").mkdir()
    (repo / "Dockerfile").write_text("ARG DOCKER_TOKEN\nENV RUNTIME_MODE=prod\n", encoding="utf-8")
    (repo / ".github" / "workflows" / "ci.yml").write_text(
        "env:\n  WORKFLOW_TOKEN: ${{ secrets.WORKFLOW_TOKEN }}\njobs:\n  test:\n    steps:\n      - name: run\n        env:\n          STEP_TOKEN: ${{ secrets.STEP_TOKEN }}\n",
        encoding="utf-8",
    )
    (repo / "deploy" / "compose.yml").write_text(
        "services:\n  app:\n    environment:\n      COMPOSE_TOKEN: value\n      - name: KUBE_TOKEN\n",
        encoding="utf-8",
    )
    (repo / "variables.tf").write_text('variable "TF_TOKEN" {}\n', encoding="utf-8")
    (repo / "README.md").write_text("Example:\n```sh\nDOC_SETTING=value\n```\n", encoding="utf-8")
    (repo / "main.py").write_text(
        "import os\n" + "\n".join(
            f"os.getenv({name!r})" for name in (
                "DOCKER_TOKEN", "RUNTIME_MODE", "WORKFLOW_TOKEN", "STEP_TOKEN",
                "COMPOSE_TOKEN", "KUBE_TOKEN", "TF_TOKEN", "DOC_SETTING",
            )
        ),
        encoding="utf-8",
    )

    result = detect_environment_variables(repo)

    declared_names = {entry["name"] for entry in result["declared"]}
    assert declared_names == {
        "DOCKER_TOKEN", "RUNTIME_MODE", "WORKFLOW_TOKEN", "STEP_TOKEN",
        "COMPOSE_TOKEN", "KUBE_TOKEN", "TF_TOKEN", "DOC_SETTING",
    }
    assert result["undeclared"] == []
    assert result["unused"] == []


# ── _iter_pruned_tree tests ─────────────────────────────────────────────


def test_iter_pruned_tree_excludes_ignored_dirs(tmp_path):
    from aletheore.scanner.detect import _iter_pruned_tree

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")
    vendored = repo / "node_modules" / "pkg"
    vendored.mkdir(parents=True)
    (vendored / "index.js").write_text("console.log('hi')\n")
    (repo / ".git" / "config").parent.mkdir(parents=True, exist_ok=True)
    (repo / ".git" / "config").write_text("[core]\n")

    pruned = list(_iter_pruned_tree(repo))
    pruned_names = {path.name for path, _ in pruned}

    assert "main.py" in pruned_names
    assert "index.js" not in pruned_names
    assert "config" not in pruned_names


def test_iter_pruned_tree_never_visits_ignored_dirs(tmp_path):
    """The whole point of the fix is fewer filesystem operations.
    Verify the walk never descends into ignored dirs, not just that the
    final result excludes files inside them."""
    from aletheore.scanner.detect import _iter_pruned_tree

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")
    ignored = repo / "node_modules" / "some-pkg"
    ignored.mkdir(parents=True)
    (ignored / "docker-compose.yml").write_text("services:\n  web: {}\n")
    (ignored / "Chart.yaml").write_text("apiVersion: v2\n")
    (ignored / "main.tf").write_text('resource "x" "y" {}\n')
    (ignored / ".env.example").write_text("FOO=bar\n")
    (ignored / "migrations").mkdir()
    (ignored / "migrations" / "001.py").write_text("x = 1\n")

    pruned = list(_iter_pruned_tree(repo))
    pruned_names = {path.name for path, _ in pruned}

    assert "docker-compose.yml" not in pruned_names
    assert "Chart.yaml" not in pruned_names
    assert "main.tf" not in pruned_names
    assert ".env.example" not in pruned_names
    assert "migrations" not in pruned_names


def test_iter_pruned_tree_does_not_follow_symlinked_directories(tmp_path):
    from aletheore.scanner.detect import _iter_pruned_tree

    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("x = 1\n")
    symlink_or_skip(repo / "linked_dir", outside, target_is_directory=True)
    (repo / "main.py").write_text("x = 1\n")

    pruned = list(_iter_pruned_tree(repo))
    pruned_names = {path.name for path, _ in pruned}

    assert "main.py" in pruned_names
    assert "secret.py" not in pruned_names


def test_six_detectors_identical_output_with_shared_walk(tmp_path):
    """Each of the six detectors produces byte-identical results when called
    with a shared pruned_tree list vs. creating their own internally."""
    from aletheore.scanner.detect import (
        _detect_declared_env_vars,
        _detect_docker_compose_services,
        _detect_helm_charts,
        _detect_kubernetes_manifests,
        _detect_migration_directories,
        _detect_terraform_files,
        _iter_pruned_tree,
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    # migration dirs
    (repo / "app" / "migrations").mkdir(parents=True)
    (repo / "app" / "migrations" / "001.py").write_text("x = 1\n")
    # docker compose
    compose = {"services": {"web": {"image": "nginx"}}}
    (repo / "docker-compose.yml").write_text(yaml.dump(compose))
    # kubernetes
    (repo / "k8s").mkdir()
    manifest = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "web"}}
    (repo / "k8s" / "deploy.yaml").write_text(yaml.dump(manifest))
    # terraform
    (repo / "infra").mkdir()
    (repo / "infra" / "main.tf").write_text('resource "x" "y" {}\n')
    # helm
    (repo / "charts" / "myapp").mkdir(parents=True)
    (repo / "charts" / "myapp" / "Chart.yaml").write_text("apiVersion: v2\n")
    # env vars
    (repo / ".env.example").write_text("FOO=bar\n")

    shared_tree = list(_iter_pruned_tree(repo))

    assert _detect_migration_directories(repo, shared_tree) == _detect_migration_directories(repo)
    assert _detect_docker_compose_services(repo, shared_tree) == _detect_docker_compose_services(repo)
    assert _detect_kubernetes_manifests(repo, shared_tree) == _detect_kubernetes_manifests(repo)
    assert _detect_terraform_files(repo, shared_tree) == _detect_terraform_files(repo)
    assert _detect_helm_charts(repo, shared_tree) == _detect_helm_charts(repo)
    assert _detect_declared_env_vars(repo, shared_tree) == _detect_declared_env_vars(repo)


def test_count_lines_matches_text_mode_iteration(tmp_path):
    from aletheore.scanner.detect import _count_lines

    samples = [b"", b"a", b"a\n", b"a\nb", b"a\r\nb\r\n", b"a\rb\rc", b"\n\n\n", b"x\r\n\ry\n\rz", "é\nü".encode()]
    for i, data in enumerate(samples):
        path = tmp_path / f"s{i}.txt"
        path.write_bytes(data)
        expected = sum(1 for _ in path.open("r", encoding="utf-8", errors="ignore"))
        assert _count_lines(data) == expected, data


def test_kubernetes_detection_skips_yaml_that_cannot_be_a_manifest(tmp_path):
    from aletheore.scanner.detect import detect_infrastructure

    (tmp_path / "deploy.yaml").write_text("apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: web\n")
    (tmp_path / "binding.yaml").write_text("title: Some devicetree binding\nproperties:\n  compatible: {}\n")
    (tmp_path / "broken.yaml").write_text("this: [is not: valid yaml\n")
    assert detect_infrastructure(tmp_path)["kubernetes_manifests"] == ["deploy.yaml"]


def _scanned_paths(repo):
    from aletheore.scanner.detect import _iter_source_files

    return sorted(p.relative_to(repo).as_posix() for p in _iter_source_files(repo))


def test_a_build_directory_inside_a_source_tree_is_source_not_build_output(tmp_path):
    # org.apache.commons.io.build is a Java package under src/main/java
    (tmp_path / "src/main/java/org/x/build").mkdir(parents=True)
    (tmp_path / "src/main/java/org/x/build/AbstractOrigin.java").write_text("package org.x.build;\npublic class AbstractOrigin {}\n")
    (tmp_path / "src/main/java/org/x/Main.java").write_text("package org.x;\npublic class Main {}\n")
    assert "src/main/java/org/x/build/AbstractOrigin.java" in _scanned_paths(tmp_path)


def test_a_top_level_build_output_directory_is_still_skipped(tmp_path):
    (tmp_path / "build/generated").mkdir(parents=True)
    (tmp_path / "build/generated/Gen.java").write_text("class Gen {}\n")
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist/bundle.js").write_text("var a = 1;\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    assert _scanned_paths(tmp_path) == ["app.py"]


def test_node_modules_is_skipped_even_inside_a_source_tree(tmp_path):
    (tmp_path / "src/node_modules/pkg").mkdir(parents=True)
    (tmp_path / "src/node_modules/pkg/index.js").write_text("module.exports = 1\n")
    (tmp_path / "src/a.js").write_text("var a = 1;\n")
    assert _scanned_paths(tmp_path) == ["src/a.js"]


def test_package_manifests_respect_exclusions_the_cap_and_depth_across_ecosystems(tmp_path, monkeypatch):
    from aletheore import manifests
    from aletheore.scanner.detect import detect_frameworks

    for rel, text in {
        "services/api/requirements.txt": "fastapi==0.1\n",
        "web/package.json": '{"dependencies": {"express": "1", "fastapi": "2"}}',
        "services/api/extra/requirements.txt": "express==1\n",
        "examples/a/requirements.txt": "django\n",
        "examples/b/requirements.txt": "django\n",
        "skip/requirements.txt": "flask\n",
        "skip/pyproject.toml": "[project]\nname='x'\n",
        ".aletheore.json": '{"ignored_paths": ["skip/requirements.txt"]}',
    }.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    monkeypatch.setattr(manifests, "MAX_MANIFEST_DIRS", 5)
    manifests.clear_manifest_cache()
    found = {f["evidence"].split(":")[0] for f in detect_frameworks(tmp_path)}
    assert found == {"web/package.json", "services/api/requirements.txt"}  # express: the shallower one


def test_frameworks_are_found_however_the_requirement_is_written(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "-r base.txt\n--index-url https://example.com/flask\n"
        "django~=4.2\nuvicorn[standard]==0.30\nfastapi ; python_version > '3'\nFlask # web\n"
    )
    assert {f["name"] for f in detect_frameworks(tmp_path)} == {"django", "uvicorn", "fastapi", "flask"}


def test_dependencies_are_found_however_pyproject_writes_them(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies = ["openai<2", "mcp>1", "llama_index!=0.1", "Qdrant_Client (>=1)", "anthropic @ https://x/y.whl"]\n'
    )
    usage = detect_ai_usage(tmp_path)
    assert {p["name"] for p in usage["providers"]} == {"openai", "anthropic"}
    assert [m["name"] for m in usage["mcp"]] == ["mcp"]
    assert [m["name"] for m in usage["orchestration"]] == ["llama-index"]
    assert [m["name"] for m in usage["vector_stores"]] == ["qdrant"]


def test_exported_variables_in_an_env_example_are_declared(tmp_path):
    (tmp_path / ".env.example").write_text("export API_URL=x\nPORT=1\nnot a name=2\n")
    assert [v["name"] for v in detect_environment_variables(tmp_path)["declared"]] == ["API_URL", "PORT"]
