import re
import sys
import threading
from unittest.mock import MagicMock, patch

import httpx
import pytest
from openai import APIConnectionError, NotFoundError

import aletheore.search_index as search_index_module

from aletheore.search_index import (
    _file_header_comment,
    _is_barrel_file,
    _is_declaration_only_file,
    _detect_query_language,
    _is_auxiliary_path,
    _is_test_path,
    _primary_symbol_docstring,
    HostedEmbeddingUnavailableError,
    EmbeddingProviderUnavailableError,
    IndexNotFoundError,
    MAX_CHUNKS_PER_FILE,
    MAX_EMBEDDING_CHARS,
    MODULE_CHUNK_MAX_LINES,
    _embed_in_batches,
    _escape_sql_literal,
    _fts_candidates,
    _is_loopback_base_url,
    _repo_id,
    _reusable_vectors,
    _rrf_fuse,
    _try_auto_install_ollama,
    _try_auto_pull_ollama_model,
    _try_auto_start_ollama_server,
    build_chunks,
    build_index,
    embed_texts,
    embed_texts_hosted,
    open_index,
    search_index,
)


def _evidence_with_module(module_path, functions, classes=None):
    return {
        "repository": {
            "modules": [
                {
                    "path": module_path,
                    "language": "python",
                    "symbols": {"functions": functions, "classes": classes or []},
                }
            ]
        }
    }


def test_build_chunks_slices_real_source_per_symbol(tmp_path):
    (tmp_path / "app.py").write_text("x = 1\ndef greet():\n    return 'hi'\n")
    evidence = _evidence_with_module(
        "app.py", [{"name": "greet", "start_line": 2, "end_line": 3}]
    )

    chunks = build_chunks(evidence, tmp_path)

    # Two chunks now: a module overview covering the pre-symbol head, then
    # the symbol itself. Without the overview nothing in the index answers
    # "what is this file for" - see MODULE_CHUNK_MAX_LINES.
    assert len(chunks) == 2
    module_chunk, chunk = chunks
    assert module_chunk["symbol_name"] is None
    assert module_chunk["start_line"] == 1
    assert "x = 1" in module_chunk["text"]
    assert "defines: greet" in module_chunk["text"]
    assert chunk["module_path"] == "app.py"
    assert chunk["symbol_name"] == "greet"
    assert chunk["start_line"] == 2
    assert chunk["end_line"] == 3
    assert "app.py::greet" in chunk["text"]
    assert "def greet():" in chunk["text"]


def test_build_chunks_reads_source_past_two_megabytes(tmp_path):
    path = tmp_path / "app.py"
    path.write_text("#" + ("x" * (2 * 1024 * 1024)) + "\ndef greet():\n    return 'late source'\n")
    evidence = _evidence_with_module(
        "app.py", [{"name": "greet", "start_line": 2, "end_line": 3}]
    )
    chunks = build_chunks(evidence, tmp_path)
    assert any(
        chunk["symbol_name"] == "greet"
        and "late source" in chunk["text"]
        and "def greet():" in chunk["text"]
        for chunk in chunks
    )


def test_build_chunks_symbol_source_indexes_by_real_newline_lines(tmp_path):
    # Real gap found in a backward audit: build_chunks read each file via
    # .splitlines() before slicing per-symbol source with symbol["start_
    # line"]/["end_line"] - real, \n-based line numbers recorded when the
    # file was parsed. splitlines() also breaks on \v, \f, \x1c-\x1e, NEL,
    # LS, and PS, none of which git treats as a line boundary (only "\n"
    # is), so a file with one of those characters anywhere earlier than a
    # symbol silently indexed the WRONG source into that symbol's chunk -
    # corrupting the search index itself, not just a citation. Ten
    # standalone form-feed characters, each its own splitlines() boundary,
    # same real construction already used for this bug class elsewhere in
    # this codebase.
    (tmp_path / "app.py").write_text(
        "x = 1\n" + ("\x0c" * 10) + "\ndef greet():\n    return 'hi'\n"
    )
    evidence = _evidence_with_module(
        "app.py", [{"name": "greet", "start_line": 3, "end_line": 4}]
    )

    chunks = build_chunks(evidence, tmp_path)

    symbol_chunk = next(c for c in chunks if c["symbol_name"] == "greet")
    assert "def greet():" in symbol_chunk["text"]
    assert "return 'hi'" in symbol_chunk["text"]


def test_build_chunks_module_head_stops_at_a_class_that_precedes_the_first_function(tmp_path):
    # Regression: code_symbols concatenates functions then classes - two
    # independently file-ordered lists, not merged/sorted by start_line - so
    # symbols[0] is only "the file's true first symbol" when a function
    # happens to come first textually. Real case: url_validation.py has
    # `class UnsafeURLError` before its first function - symbols[0] resolved
    # to the function, and the module-overview "head" chunk swallowed the
    # whole class declaration and body, content already separately indexed
    # as its own chunk.
    (tmp_path / "app.py").write_text(
        '"""Module docstring."""\n'
        "\n"
        "class UnsafeURLError(ValueError):\n"
        "    pass\n"
        "\n"
        "\n"
        "def is_disallowed_ip(ip):\n"
        "    return False\n"
    )
    evidence = _evidence_with_module(
        "app.py",
        functions=[{"name": "is_disallowed_ip", "start_line": 7, "end_line": 8}],
        classes=[{"name": "UnsafeURLError", "start_line": 3, "end_line": 4}],
    )

    chunks = build_chunks(evidence, tmp_path)

    module_chunk = next(c for c in chunks if c["symbol_name"] is None)
    assert module_chunk["end_line"] == 2
    assert "class UnsafeURLError" not in module_chunk["text"]
    assert "Module docstring" in module_chunk["text"]


def test_build_chunks_falls_back_to_whole_file_when_no_symbols(tmp_path):
    (tmp_path / "config.py").write_text("SETTING = 1\n")
    evidence = _evidence_with_module("config.py", [])

    chunks = build_chunks(evidence, tmp_path)

    assert len(chunks) == 1
    assert chunks[0]["symbol_name"] is None
    assert "SETTING = 1" in chunks[0]["text"]


def test_build_chunks_skips_module_when_file_missing_on_disk(tmp_path):
    evidence = _evidence_with_module(
        "gone.py", [{"name": "f", "start_line": 1, "end_line": 1}]
    )
    chunks = build_chunks(evidence, tmp_path)
    assert chunks == []


@patch("openai.OpenAI")
def test_embed_texts_returns_one_vector_per_input(mock_openai_class):
    mock_client = MagicMock()
    mock_openai_class.return_value = mock_client
    mock_client.embeddings.create.return_value = MagicMock(
        data=[MagicMock(embedding=[0.1, 0.2]), MagicMock(embedding=[0.3, 0.4])]
    )

    result = embed_texts(["chunk one", "chunk two"])

    assert result == [[0.1, 0.2], [0.3, 0.4]]
    call = mock_client.embeddings.create.call_args
    assert call.kwargs["input"] == ["chunk one", "chunk two"]
    assert call.kwargs["model"] == search_index_module.DEFAULT_EMBEDDING_MODEL


@patch("openai.OpenAI")
def test_embed_texts_raises_actionable_error_when_model_unavailable(mock_openai_class):
    mock_client = MagicMock()
    mock_openai_class.return_value = mock_client
    mock_client.embeddings.create.side_effect = RuntimeError("model not found")

    default_model = re.escape(search_index_module.DEFAULT_EMBEDDING_MODEL)
    with pytest.raises(
        EmbeddingProviderUnavailableError, match=f"ollama pull {default_model}"
    ):
        embed_texts(["chunk one"])


def _ollama_not_found_error(model: str = "nomic-embed-text") -> NotFoundError:
    request = httpx.Request("POST", "http://localhost:11434/v1/embeddings")
    response = httpx.Response(
        404, request=request, json={"error": {"message": f'model "{model}" not found'}}
    )
    return NotFoundError(f'model "{model}" not found', response=response, body=None)


def _ollama_connection_error() -> APIConnectionError:
    request = httpx.Request("POST", "http://localhost:11434/v1/embeddings")
    return APIConnectionError(request=request)


@patch("aletheore.search_index._try_auto_pull_ollama_model")
@patch("openai.OpenAI")
def test_embed_texts_auto_pulls_and_retries_when_model_not_found(
    mock_openai_class, mock_auto_pull
):
    # Ollama is reachable but doesn't have the model yet - a real, common
    # first-run state - so this should pull it automatically and retry
    # rather than making the user run a separate command first.
    mock_client = MagicMock()
    mock_openai_class.return_value = mock_client
    mock_client.embeddings.create.side_effect = [
        _ollama_not_found_error(),
        MagicMock(data=[MagicMock(embedding=[0.1, 0.2])]),
    ]
    mock_auto_pull.return_value = True

    result = embed_texts(["chunk one"])

    assert result == [[0.1, 0.2]]
    mock_auto_pull.assert_called_once_with(
        search_index_module.DEFAULT_EMBEDDING_MODEL, search_index_module.DEFAULT_EMBEDDING_BASE_URL
    )
    assert mock_client.embeddings.create.call_count == 2


@patch("aletheore.search_index.has_api_key", return_value=False)
@patch("aletheore.search_index._try_auto_pull_ollama_model", return_value=False)
@patch("openai.OpenAI")
def test_embed_texts_raises_actionable_error_when_auto_pull_fails(
    mock_openai_class, mock_auto_pull, mock_has_api_key
):
    mock_client = MagicMock()
    mock_openai_class.return_value = mock_client
    mock_client.embeddings.create.side_effect = _ollama_not_found_error()

    default_model = re.escape(search_index_module.DEFAULT_EMBEDDING_MODEL)
    with pytest.raises(
        EmbeddingProviderUnavailableError, match=f"ollama pull {default_model}"
    ):
        embed_texts(["chunk one"])

    mock_auto_pull.assert_called_once_with(
        search_index_module.DEFAULT_EMBEDDING_MODEL, search_index_module.DEFAULT_EMBEDDING_BASE_URL
    )


@patch("aletheore.search_index.shutil.which", return_value=None)
@patch("aletheore.search_index.has_api_key", return_value=False)
@patch("openai.OpenAI")
def test_embed_texts_shows_setup_instructions_when_ollama_unreachable(
    mock_openai_class, mock_has_api_key, mock_which
):
    # Distinct from the model-not-found case above: Ollama itself isn't
    # running (or isn't installed) at all, so pulling a model would just
    # fail too - point the user at real setup steps instead. shutil.which
    # mocked to None (no ollama on PATH, and this platform-gated install
    # attempt below returns False without prompting since sys.platform
    # isn't overridden here) so the new auto-install/start attempt below
    # cleanly declines rather than touching this test machine's real,
    # actually-installed ollama.
    mock_client = MagicMock()
    mock_openai_class.return_value = mock_client
    mock_client.embeddings.create.side_effect = _ollama_connection_error()

    with pytest.raises(EmbeddingProviderUnavailableError) as exc_info:
        embed_texts(["chunk one"], ollama_install_confirm_fn=lambda: False)

    message = str(exc_info.value)
    # Not "ollama.com" - a bare-domain substring check reads to a static
    # analyzer (CodeQL flagged this exact pre-existing pattern as
    # py/incomplete-url-substring-sanitization) as an attempted URL-trust
    # decision, which is genuinely bypassable there ("evil.com/ollama.com"
    # also contains it) - irrelevant to what this assertion actually
    # checks (that the setup-instructions hint text was used), but easy
    # to avoid entirely by asserting on real instructional text instead.
    assert "Ollama doesn't appear to be running" in message
    assert f"ollama pull {search_index_module.DEFAULT_EMBEDDING_MODEL}" in message
    assert "ollama serve" in message


@patch("aletheore.search_index._try_auto_start_ollama_server")
@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
@patch("openai.OpenAI")
def test_embed_texts_auto_starts_ollama_server_and_retries_when_connection_refused(
    mock_openai_class, mock_which, mock_auto_start
):
    # ollama is already installed (on PATH) but its server isn't running -
    # a normal first-run or post-reboot state - so this should start it
    # and retry rather than making the user run 'ollama serve' themselves.
    mock_client = MagicMock()
    mock_openai_class.return_value = mock_client
    mock_client.embeddings.create.side_effect = [
        _ollama_connection_error(),
        MagicMock(data=[MagicMock(embedding=[0.1, 0.2])]),
    ]
    mock_auto_start.return_value = True

    result = embed_texts(["chunk one"])

    assert result == [[0.1, 0.2]]
    mock_auto_start.assert_called_once_with(search_index_module.DEFAULT_EMBEDDING_BASE_URL)
    assert mock_client.embeddings.create.call_count == 2


@patch("aletheore.search_index._try_auto_start_ollama_server")
@patch("aletheore.search_index._try_auto_install_ollama")
@patch("aletheore.search_index.shutil.which")
@patch("openai.OpenAI")
def test_embed_texts_installs_then_starts_ollama_when_binary_is_missing(
    mock_openai_class, mock_which, mock_auto_install, mock_auto_start
):
    # Nothing on PATH at all (a genuinely fresh machine) - install must run
    # BEFORE start is even attempted, and start must only be attempted once
    # the binary is confirmed present afterward.
    mock_client = MagicMock()
    mock_openai_class.return_value = mock_client
    mock_client.embeddings.create.side_effect = [
        _ollama_connection_error(),
        MagicMock(data=[MagicMock(embedding=[0.1, 0.2])]),
    ]
    # First check (before install): not on PATH. Second check (after a
    # successful install): now on PATH.
    mock_which.side_effect = [None, "/usr/local/bin/ollama"]
    mock_auto_install.return_value = True
    mock_auto_start.return_value = True

    confirm = lambda: True  # noqa: E731
    result = embed_texts(["chunk one"], ollama_install_confirm_fn=confirm)

    assert result == [[0.1, 0.2]]
    mock_auto_install.assert_called_once_with(confirm)
    mock_auto_start.assert_called_once_with(search_index_module.DEFAULT_EMBEDDING_BASE_URL)


@patch("aletheore.search_index._try_auto_install_ollama")
@patch("aletheore.search_index._try_auto_start_ollama_server")
@patch("aletheore.search_index.has_api_key", return_value=False)
@patch("openai.OpenAI")
def test_embed_texts_never_auto_remediates_a_remote_base_url(
    mock_openai_class, mock_has_api_key, mock_auto_start, mock_auto_install
):
    # Real Flash Review finding: base_url is fully general (accepts any
    # host, even though nothing currently exposes overriding it to a
    # remote Ollama) - auto-install/auto-start only ever make sense for a
    # LOCAL Ollama. A remote host being unreachable must never spawn a
    # pointless local `ollama serve`, or try installing Ollama locally
    # either - neither does anything to fix a remote outage.
    mock_client = MagicMock()
    mock_openai_class.return_value = mock_client
    mock_client.embeddings.create.side_effect = _ollama_connection_error()

    with pytest.raises(EmbeddingProviderUnavailableError):
        embed_texts(["chunk one"], base_url="http://embeddings.example.com/v1")

    mock_auto_install.assert_not_called()
    mock_auto_start.assert_not_called()


@patch("aletheore.search_index._try_auto_install_ollama", return_value=False)
@patch("aletheore.search_index.shutil.which", return_value=None)
@patch("aletheore.search_index.has_api_key", return_value=False)
@patch("openai.OpenAI")
def test_embed_texts_does_not_attempt_start_when_install_fails(
    mock_openai_class, mock_has_api_key, mock_which, mock_auto_install
):
    # If install fails (declined, network error, etc.), 'ollama' is still
    # not on PATH - there is nothing to start, and attempting to would
    # just be another guaranteed failure.
    mock_client = MagicMock()
    mock_openai_class.return_value = mock_client
    mock_client.embeddings.create.side_effect = _ollama_connection_error()

    with patch("aletheore.search_index._try_auto_start_ollama_server") as mock_auto_start:
        with pytest.raises(EmbeddingProviderUnavailableError):
            embed_texts(["chunk one"])
        mock_auto_start.assert_not_called()


@patch("aletheore.search_index._try_auto_start_ollama_server", return_value=False)
@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
@patch("aletheore.search_index.has_api_key", return_value=False)
@patch("openai.OpenAI")
def test_embed_texts_falls_through_to_setup_instructions_when_auto_start_fails(
    mock_openai_class, mock_has_api_key, mock_which, mock_auto_start
):
    mock_client = MagicMock()
    mock_openai_class.return_value = mock_client
    mock_client.embeddings.create.side_effect = _ollama_connection_error()

    with pytest.raises(EmbeddingProviderUnavailableError) as exc_info:
        embed_texts(["chunk one"])

    # Not "ollama.com" - see the identical CodeQL note on the sibling
    # assertion above.
    assert "Ollama doesn't appear to be running" in str(exc_info.value)
    # Only the original connection error should ever have been attempted -
    # a failed start must not retry the embeddings call at all.
    assert mock_client.embeddings.create.call_count == 1


@patch("aletheore.search_index._try_auto_pull_ollama_model", return_value=True)
@patch("aletheore.search_index._try_auto_start_ollama_server", return_value=True)
@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
@patch("openai.OpenAI")
def test_embed_texts_chains_into_auto_pull_after_a_fresh_server_start(
    mock_openai_class, mock_which, mock_auto_start, mock_auto_pull
):
    # A server that just started (or was just installed) has no model
    # pulled yet either - the retry after auto-start should itself hit
    # NotFoundError and fall through into the EXISTING auto-pull-and-retry
    # path, not a dead end. Three calls total: original failure, retry
    # after start (still missing the model), retry after pull (succeeds).
    mock_client = MagicMock()
    mock_openai_class.return_value = mock_client
    mock_client.embeddings.create.side_effect = [
        _ollama_connection_error(),
        _ollama_not_found_error(),
        MagicMock(data=[MagicMock(embedding=[0.1, 0.2])]),
    ]

    result = embed_texts(["chunk one"])

    assert result == [[0.1, 0.2]]
    assert mock_client.embeddings.create.call_count == 3
    mock_auto_start.assert_called_once()
    mock_auto_pull.assert_called_once()


@patch("aletheore.search_index.shutil.which", return_value=None)
def test_try_auto_pull_returns_false_when_ollama_cli_not_on_path(mock_which):
    assert _try_auto_pull_ollama_model("nomic-embed-text") is False


@patch("aletheore.search_index.subprocess.run")
@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
def test_try_auto_pull_returns_true_on_successful_pull(mock_which, mock_run):
    mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")

    assert _try_auto_pull_ollama_model("nomic-embed-text") is True

    args = mock_run.call_args[0][0]
    # Bandit B607: a bare "ollama" re-resolves PATH at execution time even
    # though shutil.which just resolved it above - use that resolved path.
    assert args == ["/usr/local/bin/ollama", "pull", "nomic-embed-text"]


@patch("aletheore.search_index.httpx.get")
@patch("aletheore.search_index.subprocess.run")
@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
def test_try_auto_pull_skips_digest_check_for_a_non_default_model(mock_which, mock_run, mock_get):
    """The expected digest is only known for DEFAULT_EMBEDDING_MODEL - a
    custom model (env override, or these tests' own generic example
    string) has nothing to verify against, so no HTTP call should happen
    at all for it, not a call that trivially "passes" some other way."""
    mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")

    assert _try_auto_pull_ollama_model("nomic-embed-text") is True

    mock_get.assert_not_called()


@patch("aletheore.search_index.httpx.get")
def test_verify_ollama_model_digest_strips_a_trailing_slash_before_the_v1_suffix(mock_get):
    """Flash Review on #516: base_url.removesuffix('/v1').removesuffix('/')
    is a no-op on a trailing-slash input ('.../v1/' doesn't end in '/v1'),
    so the request went to '.../v1/api/tags' instead of Ollama's real
    '.../api/tags' - silently skipping the check for that valid URL form.
    """
    mock_get.return_value = MagicMock(status_code=200, json=lambda: {"models": []})

    search_index_module._verify_ollama_model_digest(
        search_index_module.DEFAULT_EMBEDDING_MODEL, "http://localhost:11434/v1/"
    )

    mock_get.assert_called_once_with("http://localhost:11434/api/tags", timeout=10.0)


@patch("aletheore.search_index.httpx.get")
@patch("aletheore.search_index.subprocess.run")
@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
def test_try_auto_pull_warns_when_the_default_models_digest_has_drifted(
    mock_which, mock_run, mock_get, capsys
):
    """Flash Review on #516: `:latest` is mutable and Ollama has no way to
    pin a commit (confirmed - see DEFAULT_EMBEDDING_MODEL's own comment).
    A mismatch must warn, not silently proceed - but also must not fail
    the pull outright, since a legitimate upstream update shouldn't block
    indexing, only be visible."""
    mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
    mock_get.return_value = MagicMock(
        status_code=200,
        json=lambda: {
            "models": [
                {"name": search_index_module.DEFAULT_EMBEDDING_MODEL, "digest": "deadbeef" * 8}
            ]
        },
    )

    result = _try_auto_pull_ollama_model(search_index_module.DEFAULT_EMBEDDING_MODEL)

    assert result is True
    warning = capsys.readouterr().err
    assert "digest" in warning.lower()
    assert search_index_module._EXPECTED_DEFAULT_MODEL_DIGEST[:12] in warning
    assert "deadbeef" in warning


@patch("aletheore.search_index.httpx.get")
@patch("aletheore.search_index.subprocess.run")
@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
def test_try_auto_pull_does_not_warn_when_the_digest_matches(mock_which, mock_run, mock_get, capsys):
    mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
    mock_get.return_value = MagicMock(
        status_code=200,
        json=lambda: {
            "models": [
                {
                    "name": search_index_module.DEFAULT_EMBEDDING_MODEL,
                    "digest": search_index_module._EXPECTED_DEFAULT_MODEL_DIGEST,
                }
            ]
        },
    )

    result = _try_auto_pull_ollama_model(search_index_module.DEFAULT_EMBEDDING_MODEL)

    assert result is True
    assert "digest" not in capsys.readouterr().err.lower()


@patch("aletheore.search_index.httpx.get", side_effect=RuntimeError("connection refused"))
@patch("aletheore.search_index.subprocess.run")
@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
def test_try_auto_pull_survives_a_failed_digest_check(mock_which, mock_run, mock_get):
    """Best-effort like everything else in this function - the digest
    check is a defense-in-depth extra, not a new way for a real pull to
    start failing."""
    mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")

    assert _try_auto_pull_ollama_model(search_index_module.DEFAULT_EMBEDDING_MODEL) is True


@patch("aletheore.search_index.subprocess.run")
@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
def test_try_auto_pull_returns_false_on_nonzero_exit(mock_which, mock_run):
    mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="pull failed: EOF")

    assert _try_auto_pull_ollama_model("nomic-embed-text") is False


@patch("aletheore.search_index.subprocess.run", side_effect=OSError("no such file"))
@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
def test_try_auto_pull_returns_false_when_subprocess_raises(mock_which, mock_run):
    assert _try_auto_pull_ollama_model("nomic-embed-text") is False


# ---------------------------------------------------------------------------
# _is_loopback_base_url
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "base_url",
    [
        "http://localhost:11434/v1",
        "http://127.0.0.1:11434/v1",
        "http://127.5.5.5:11434/v1",
        "http://[::1]:11434/v1",
    ],
)
def test_is_loopback_base_url_recognizes_real_loopback_forms(base_url):
    assert _is_loopback_base_url(base_url) is True


@pytest.mark.parametrize(
    "base_url",
    [
        "http://embeddings.example.com/v1",
        "http://192.168.1.50:11434/v1",
        "https://10.0.0.5:11434/v1",
    ],
)
def test_is_loopback_base_url_rejects_real_remote_hosts(base_url):
    assert _is_loopback_base_url(base_url) is False


def test_is_loopback_base_url_handles_a_url_with_no_host_gracefully():
    assert _is_loopback_base_url("not-a-url") is False


# ---------------------------------------------------------------------------
# _try_auto_install_ollama
# ---------------------------------------------------------------------------


@patch("aletheore.search_index.sys.platform", "darwin")
@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
def test_auto_install_returns_true_immediately_when_already_on_path(mock_which):
    # Nothing to install - and critically, no confirm prompt should even
    # be reached, since there is nothing to ask permission for.
    confirm = MagicMock(return_value=False)
    assert _try_auto_install_ollama(confirm) is True
    confirm.assert_not_called()


@patch("aletheore.search_index.sys.platform", "win32")
@patch("aletheore.search_index.shutil.which", return_value=None)
def test_auto_install_returns_false_on_windows_without_prompting(mock_which):
    # Ollama documents no equivalent scripted/silent install for Windows -
    # must not guess at one, and must not even ask, since there's nothing
    # this code could actually do if the user said yes.
    confirm = MagicMock(return_value=True)
    assert _try_auto_install_ollama(confirm) is False
    confirm.assert_not_called()


@patch("aletheore.search_index.httpx.get")
@patch("aletheore.search_index.sys.platform", "darwin")
@patch("aletheore.search_index.shutil.which", return_value=None)
def test_auto_install_does_not_download_anything_when_declined(mock_which, mock_get):
    assert _try_auto_install_ollama(lambda: False) is False
    mock_get.assert_not_called()


@patch("aletheore.search_index.shutil.which")
@patch("aletheore.search_index.subprocess.run")
@patch("aletheore.search_index.httpx.get")
@patch("aletheore.search_index.sys.platform", "darwin")
def test_auto_install_downloads_and_runs_the_real_installer_script_on_confirm(
    mock_get, mock_run, mock_which
):
    # Not on PATH before, on PATH after a clean install - the exact script
    # Ollama's own docs publish, run via the shutil.which-resolved `sh`
    # path, not a bare "sh" string and not a guessed alternative.
    mock_which.side_effect = [None, "/bin/sh", "/usr/local/bin/ollama"]
    mock_get.return_value = MagicMock(text="#!/bin/sh\necho installing", status_code=200)
    mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")

    assert _try_auto_install_ollama(lambda: True) is True

    mock_get.assert_called_once_with(
        "https://ollama.com/install.sh", timeout=30.0, follow_redirects=True
    )
    run_args, run_kwargs = mock_run.call_args
    assert run_args[0] == ["/bin/sh"]
    assert run_kwargs["input"] == "#!/bin/sh\necho installing"


@patch("aletheore.search_index.shutil.which", return_value=None)
@patch("aletheore.search_index.subprocess.run")
@patch("aletheore.search_index.httpx.get", side_effect=httpx.ConnectError("no network"))
@patch("aletheore.search_index.sys.platform", "darwin")
def test_auto_install_returns_false_when_the_installer_cannot_be_downloaded(
    mock_get, mock_run, mock_which
):
    assert _try_auto_install_ollama(lambda: True) is False
    mock_run.assert_not_called()


@patch("aletheore.search_index.shutil.which", side_effect=lambda name: None)
@patch("aletheore.search_index.subprocess.run")
@patch("aletheore.search_index.httpx.get")
@patch("aletheore.search_index.sys.platform", "darwin")
def test_auto_install_returns_false_when_sh_is_unavailable(
    mock_get, mock_run, mock_which
):
    # Neither "ollama" nor "sh" resolve - caught by the shutil.which check
    # before ever attempting to exec, not discovered via an OSError at
    # run time.
    mock_get.return_value = MagicMock(text="#!/bin/sh", status_code=200)
    assert _try_auto_install_ollama(lambda: True) is False
    mock_run.assert_not_called()


@patch("aletheore.search_index.shutil.which", side_effect=lambda name: "/bin/sh" if name == "sh" else None)
@patch("aletheore.search_index.subprocess.run")
@patch("aletheore.search_index.httpx.get")
@patch("aletheore.search_index.sys.platform", "darwin")
def test_auto_install_returns_false_on_nonzero_install_exit(
    mock_get, mock_run, mock_which
):
    mock_get.return_value = MagicMock(text="#!/bin/sh", status_code=200)
    mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="permission denied")

    assert _try_auto_install_ollama(lambda: True) is False


@patch("aletheore.search_index.shutil.which", side_effect=lambda name: "/bin/sh" if name == "sh" else None)
@patch("aletheore.search_index.subprocess.run")
@patch("aletheore.search_index.httpx.get")
@patch("aletheore.search_index.sys.platform", "darwin")
def test_auto_install_returns_false_when_ollama_still_not_on_path_after_clean_exit(
    mock_get, mock_run, mock_which
):
    # A clean exit code alone is never trusted - only a real, re-checked
    # PATH lookup counts as success.
    mock_get.return_value = MagicMock(text="#!/bin/sh", status_code=200)
    mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")

    assert _try_auto_install_ollama(lambda: True) is False


# ---------------------------------------------------------------------------
# _try_auto_start_ollama_server
# ---------------------------------------------------------------------------


@patch("aletheore.search_index.shutil.which", return_value=None)
def test_auto_start_returns_false_when_ollama_not_on_path(mock_which):
    assert _try_auto_start_ollama_server() is False


@patch("aletheore.search_index.time.sleep")
@patch("aletheore.search_index.httpx.get")
@patch("aletheore.search_index.subprocess.Popen")
@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
def test_auto_start_spawns_serve_and_returns_true_once_reachable(
    mock_which, mock_popen, mock_get, mock_sleep
):
    mock_get.side_effect = [
        httpx.ConnectError("not up yet"),
        MagicMock(status_code=200),
    ]

    assert _try_auto_start_ollama_server("http://localhost:11434/v1") is True

    popen_args, popen_kwargs = mock_popen.call_args
    # Bandit B607: use the path shutil.which just resolved, not a bare name.
    assert popen_args[0] == ["/usr/local/bin/ollama", "serve"]
    # Real gap found on Windows CI: this test doesn't pin sys.platform (unlike
    # test_auto_start_uses_windows_detachment_flags_not_start_new_session
    # below, which deliberately does), so it runs the real detachment branch
    # for whatever host actually runs it - start_new_session on POSIX,
    # creationflags on win32 (confirmed live: Windows CI reported
    # popen_kwargs == {..., "creationflags": 134218240}, no start_new_session
    # key at all). The code was already correctly platform-conditional; only
    # this assertion assumed POSIX unconditionally.
    if sys.platform == "win32":
        assert popen_kwargs.get("creationflags") is not None
    else:
        # POSIX detachment: puts the child in its own session so it survives
        # this process exiting rather than being cleaned up together.
        assert popen_kwargs.get("start_new_session") is True
    mock_get.assert_called_with("http://localhost:11434/api/tags", timeout=2.0)


@patch("aletheore.search_index.subprocess.CREATE_NO_WINDOW", 0x08000000, create=True)
@patch("aletheore.search_index.subprocess.CREATE_NEW_PROCESS_GROUP", 0x00000200, create=True)
@patch("aletheore.search_index.sys.platform", "win32")
@patch("aletheore.search_index.time.sleep")
@patch("aletheore.search_index.httpx.get")
@patch("aletheore.search_index.subprocess.Popen")
@patch("aletheore.search_index.shutil.which", return_value="C:\\ollama\\ollama.exe")
def test_auto_start_uses_windows_detachment_flags_not_start_new_session(
    mock_which, mock_popen, mock_get, mock_sleep
):
    # Real gap caught by the user: start_new_session doesn't exist on
    # Windows - the equivalent is CREATE_NEW_PROCESS_GROUP (so a Ctrl+C to
    # this process's console doesn't kill the detached server too) plus
    # CREATE_NO_WINDOW (ollama.exe is a console-subsystem binary and would
    # otherwise flash a visible window into existence). CREATE_NEW_PROCESS_
    # GROUP/CREATE_NO_WINDOW don't exist on non-Windows `subprocess`
    # modules at all (confirmed: hasattr is False on macOS/Linux), so
    # they're patched in here with create=True rather than assumed present.
    mock_get.return_value = MagicMock(status_code=200)

    assert _try_auto_start_ollama_server() is True

    popen_args, popen_kwargs = mock_popen.call_args
    assert popen_args[0] == ["C:\\ollama\\ollama.exe", "serve"]
    assert "start_new_session" not in popen_kwargs
    assert popen_kwargs.get("creationflags") == 0x08000000 | 0x00000200


@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
@patch("aletheore.search_index.subprocess.Popen", side_effect=OSError("cannot fork"))
def test_auto_start_returns_false_when_spawning_fails(mock_popen, mock_which):
    assert _try_auto_start_ollama_server() is False


@patch("aletheore.search_index.time.sleep")
@patch("aletheore.search_index.time.monotonic")
@patch("aletheore.search_index.httpx.get", side_effect=httpx.ConnectError("still down"))
@patch("aletheore.search_index.subprocess.Popen")
@patch("aletheore.search_index.shutil.which", return_value="/usr/local/bin/ollama")
def test_auto_start_gives_up_after_the_timeout(
    mock_which, mock_popen, mock_get, mock_monotonic, mock_sleep
):
    # time.monotonic mocked so this test doesn't actually wait out the
    # real OLLAMA_SERVER_START_TIMEOUT_SECONDS - one call to establish the
    # deadline, one in-time while-check (attempt fails), one past-deadline
    # while-check that ends the loop.
    mock_monotonic.side_effect = [0.0, 5.0, 999.0]

    assert _try_auto_start_ollama_server() is False
    assert mock_get.call_count == 1


@patch("aletheore.search_index.has_api_key", return_value=False)
@patch("openai.OpenAI")
def test_embed_texts_raises_ollama_error_when_no_openai_key_configured(
    mock_openai_class, mock_has_api_key, tmp_path
):
    mock_client = MagicMock()
    mock_openai_class.return_value = mock_client
    mock_client.embeddings.create.side_effect = RuntimeError("connection refused")

    default_model = re.escape(search_index_module.DEFAULT_EMBEDDING_MODEL)
    with pytest.raises(
        EmbeddingProviderUnavailableError, match=f"ollama pull {default_model}"
    ):
        embed_texts(["chunk one"], credentials_path=tmp_path / "credentials.json")

    mock_has_api_key.assert_called_once_with(
        "OPENAI_API_KEY", "OpenAI", tmp_path / "credentials.json"
    )


@patch("aletheore.search_index.sys")
@patch("aletheore.search_index.get_api_key", return_value="sk-test-key")
@patch("aletheore.search_index.has_api_key", return_value=True)
@patch("openai.OpenAI")
def test_embed_texts_falls_back_to_openai_when_ollama_unavailable(
    mock_openai_class, mock_has_api_key, mock_get_api_key, mock_sys, tmp_path
):
    mock_sys.stdin.isatty.return_value = True

    ollama_client = MagicMock()
    ollama_client.embeddings.create.side_effect = RuntimeError("connection refused")
    openai_client = MagicMock()
    openai_client.embeddings.create.return_value = MagicMock(
        data=[MagicMock(embedding=[0.5, 0.6])]
    )
    mock_openai_class.side_effect = [ollama_client, openai_client]

    confirm_fn = MagicMock(return_value=True)

    result = embed_texts(
        ["chunk one"], credentials_path=tmp_path / "credentials.json", confirm_fn=confirm_fn
    )

    assert result == [[0.5, 0.6]]
    confirm_fn.assert_called_once()
    openai_call = openai_client.embeddings.create.call_args
    assert openai_call.kwargs["model"] == "text-embedding-3-small"
    assert openai_call.kwargs["input"] == ["chunk one"]
    second_client_call = mock_openai_class.call_args_list[1]
    assert second_client_call.kwargs["base_url"] == "https://api.openai.com/v1"
    assert second_client_call.kwargs["api_key"] == "sk-test-key"


@patch("aletheore.search_index.sys")
@patch("aletheore.search_index.get_api_key", return_value="sk-test-key")
@patch("aletheore.search_index.has_api_key", return_value=True)
@patch("openai.OpenAI")
def test_embed_texts_raises_when_openai_fallback_declined(
    mock_openai_class, mock_has_api_key, mock_get_api_key, mock_sys, tmp_path
):
    mock_sys.stdin.isatty.return_value = True
    ollama_client = MagicMock()
    ollama_client.embeddings.create.side_effect = RuntimeError("connection refused")
    mock_openai_class.return_value = ollama_client

    confirm_fn = MagicMock(return_value=False)

    with pytest.raises(EmbeddingProviderUnavailableError, match="declined"):
        embed_texts(
            ["chunk one"], credentials_path=tmp_path / "credentials.json", confirm_fn=confirm_fn
        )

    confirm_fn.assert_called_once()
    assert mock_openai_class.call_count == 1


@patch("aletheore.search_index.sys")
@patch("aletheore.search_index.get_api_key", return_value="sk-test-key")
@patch("aletheore.search_index.has_api_key", return_value=True)
@patch("openai.OpenAI")
def test_embed_texts_refuses_fallback_when_not_interactive(
    mock_openai_class, mock_has_api_key, mock_get_api_key, mock_sys, tmp_path
):
    mock_sys.stdin.isatty.return_value = False
    ollama_client = MagicMock()
    ollama_client.embeddings.create.side_effect = RuntimeError("connection refused")
    mock_openai_class.return_value = ollama_client

    with pytest.raises(EmbeddingProviderUnavailableError, match="interactive"):
        embed_texts(["chunk one"], credentials_path=tmp_path / "credentials.json")

    assert mock_openai_class.call_count == 1
    mock_get_api_key.assert_not_called()


@patch("aletheore.search_index.sys")
@patch("aletheore.search_index.get_api_key", return_value="sk-test-key")
@patch("aletheore.search_index.has_api_key", return_value=True)
@patch("openai.OpenAI")
def test_embed_texts_names_both_failures_when_openai_also_fails(
    mock_openai_class, mock_has_api_key, mock_get_api_key, mock_sys, tmp_path
):
    mock_sys.stdin.isatty.return_value = True
    ollama_client = MagicMock()
    ollama_client.embeddings.create.side_effect = RuntimeError("connection refused")
    openai_client = MagicMock()
    openai_client.embeddings.create.side_effect = RuntimeError("invalid api key")
    mock_openai_class.side_effect = [ollama_client, openai_client]

    with pytest.raises(EmbeddingProviderUnavailableError, match="Ollama unavailable.*OpenAI"):
        embed_texts(
            ["chunk one"],
            credentials_path=tmp_path / "credentials.json",
            confirm_fn=lambda: True,
        )


@patch("aletheore.search_index.embed_texts")
def test_build_index_creates_lancedb_table(mock_embed_texts, tmp_path):
    (tmp_path / "app.py").write_text("def greet():\n    return 'hi'\n")
    evidence = _evidence_with_module(
        "app.py", [{"name": "greet", "start_line": 1, "end_line": 2}]
    )
    mock_embed_texts.return_value = [[0.1, 0.2]]

    count = build_index(tmp_path, evidence)

    assert count == 1
    assert (tmp_path / ".aletheore" / "index.lancedb").exists()


def test_build_index_leaves_a_queryable_keyword_table_when_embedding_fails(tmp_path):
    """Embedding a large repo takes minutes; the keyword-only table is written
    before the first embedding call, so a build that dies partway through
    still leaves the repo searchable without any provider being reachable."""
    (tmp_path / "auth.py").write_text("def login():\n    return True\n")
    evidence = _evidence_with_module(
        "auth.py", [{"name": "login", "start_line": 1, "end_line": 2}]
    )

    with patch(
        "aletheore.search_index.embed_texts", side_effect=RuntimeError("provider died")
    ):
        with pytest.raises(RuntimeError):
            build_index(tmp_path, evidence, allow_hosted=False)

    from aletheore.search_index import FTS_TABLE_NAME, _index_path
    import lancedb

    db = lancedb.connect(str(_index_path(tmp_path)))
    assert FTS_TABLE_NAME in db.table_names()
    keyword_table = db.open_table(FTS_TABLE_NAME)
    assert "vector" not in keyword_table.schema.names
    assert keyword_table.search("login", query_type="fts").limit(5).to_list()

    with patch("aletheore.search_index.embed_texts") as embed:
        results = search_index(tmp_path, "login", k=5)

    assert results
    assert any(result["module_path"] == "auth.py" for result in results)
    embed.assert_not_called()


def test_successful_build_drops_the_keyword_table_and_normal_search_still_works(tmp_path):
    (tmp_path / "auth.py").write_text("def login():\n    return True\n")
    evidence = _evidence_with_module(
        "auth.py", [{"name": "login", "start_line": 1, "end_line": 2}]
    )

    with patch(
        "aletheore.search_index.embed_texts",
        side_effect=lambda texts: [[0.1, 0.2] for _ in texts],
    ):
        build_index(tmp_path, evidence, allow_hosted=False)

    from aletheore.search_index import FTS_TABLE_NAME, _index_path
    import lancedb

    db = lancedb.connect(str(_index_path(tmp_path)))
    assert FTS_TABLE_NAME not in db.table_names()

    with patch(
        "aletheore.search_index.embed_texts",
        side_effect=lambda texts: [[0.1, 0.2] for _ in texts],
    ):
        results = search_index(tmp_path, "login", k=5)

    assert results
    assert all("keyword_only" not in result for result in results)


def test_search_index_raises_when_neither_table_exists(tmp_path):
    with pytest.raises(IndexNotFoundError):
        search_index(tmp_path, "anything")


def test_search_index_does_not_hide_dimension_mismatch_behind_keyword_fallback(tmp_path):
    from aletheore.search_index import IndexDimensionMismatchError

    table = MagicMock()
    table.schema.field.return_value.type.list_size = 1536
    with patch("aletheore.search_index.open_index", return_value=table), patch(
        "aletheore.search_index._open_fts_table"
    ) as open_fts, patch(
        "aletheore.search_index._embed_in_batches",
        return_value=([[0.0] * 768], "local:test"),
    ):
        with pytest.raises(IndexDimensionMismatchError):
            search_index(tmp_path, "anything")
        open_fts.assert_not_called()


def test_search_index_does_not_fallback_when_open_index_reports_dimension_mismatch(tmp_path):
    from aletheore.search_index import IndexDimensionMismatchError

    mismatch = IndexDimensionMismatchError("index dimension mismatch")
    with patch("aletheore.search_index.open_index", side_effect=mismatch), patch(
        "aletheore.search_index._open_fts_table"
    ) as open_fts:
        with pytest.raises(IndexDimensionMismatchError) as exc_info:
            search_index(tmp_path, "anything")

    assert exc_info.value is mismatch
    open_fts.assert_not_called()


def test_keyword_only_results_carry_the_marker(tmp_path):
    """Callers (the CLI especially) need to know the answer came from the
    stand-in table while embeddings were still building."""
    from aletheore.search_index import _index_path

    search_index_module._write_keyword_index(
        _index_path(tmp_path),
        [
            {
                "module_path": "auth.py",
                "symbol_name": "login",
                "start_line": 1,
                "end_line": 2,
                "language": "python",
                "imports": [],
                "is_declaration_only": False,
                "is_barrel_file": False,
                "text": "auth.py::login (python)\ndef login():\n    return True",
                "chunk_hash": "abc",
            }
        ],
    )

    with patch("aletheore.search_index.embed_texts") as embed:
        results = search_index(tmp_path, "login", k=5)

    assert results
    assert all(result["keyword_only"] is True for result in results)
    assert results[0]["module_path"] == "auth.py"
    embed.assert_not_called()


def test_open_index_raises_when_missing(tmp_path):
    with pytest.raises(IndexNotFoundError):
        open_index(tmp_path)


def test_open_index_returns_a_cached_handle_across_calls(tmp_path):
    """The whole point of the in-process cache: a long-lived process (the
    MCP server especially) that calls open_index once per query must not
    reconnect() and open_table() from disk every time."""
    (tmp_path / "app.py").write_text("def f():\n    return 1\n")
    evidence = _evidence_with_module("app.py", [{"name": "f", "start_line": 1, "end_line": 2}])
    with patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.1] * 768] * len(t)):
        build_index(tmp_path, evidence)

    first = open_index(tmp_path)
    second = open_index(tmp_path)

    assert first is second


def test_open_index_sees_a_full_rebuild_through_a_separate_connection(tmp_path):
    """The correctness half of the same cache: build_index opens its own
    fresh lancedb.connect(), entirely independent of whatever open_index
    cached - a cached handle must still see a later mode="overwrite"
    rebuild, not keep serving the version it was opened at. Verified
    directly against a real LanceDB table (not mocked) that
    Table.checkout_latest() picks up a full overwrite done through a
    separate connection before trusting it in open_index itself.

    The file's content (not just the mocked embed_texts return value) has
    to change between the two builds - build_index has its own,
    independent chunk-hash-based vector-reuse optimization, and reusing
    the same content would legitimately skip re-embedding regardless of
    what the mock returns, proving nothing about open_index's cache."""
    (tmp_path / "app.py").write_text("def f():\n    return 1\n")
    evidence = _evidence_with_module("app.py", [{"name": "f", "start_line": 1, "end_line": 2}])
    with patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.1] * 768] * len(t)):
        build_index(tmp_path, evidence)

    cached = open_index(tmp_path)
    assert cached.to_arrow().to_pylist()[0]["vector"] == pytest.approx([0.1] * 768)

    (tmp_path / "app.py").write_text("def f():\n    return 2\n")
    with patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.9] * 768] * len(t)):
        build_index(tmp_path, evidence)

    refreshed = open_index(tmp_path)
    assert refreshed.to_arrow().to_pylist()[0]["vector"] == pytest.approx([0.9] * 768)


def test_open_index_is_safe_under_concurrent_calls(tmp_path):
    """The lock exists because the MCP server can serve concurrent tool
    calls - many threads racing open_index() on the same repo must not
    raise and must all converge on the one cached handle."""
    (tmp_path / "app.py").write_text("def f():\n    return 1\n")
    evidence = _evidence_with_module("app.py", [{"name": "f", "start_line": 1, "end_line": 2}])
    with patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.1] * 768] * len(t)):
        build_index(tmp_path, evidence)

    results = []
    errors = []

    def _open():
        try:
            results.append(open_index(tmp_path))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_open) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert len(results) == 16
    assert len({id(r) for r in results}) == 1


def test_search_index_raises_a_clear_error_on_dimension_mismatch(tmp_path):
    """An index built with 1536-dim hosted vectors, searched with a 768-dim
    local query vector, must fail with an actionable message - not an
    opaque LanceDB internal error and not silently wrong rankings."""
    from aletheore.search_index import (
        IndexDimensionMismatchError,
        TABLE_NAME,
        _index_path,
        search_index,
    )
    import lancedb

    repo = tmp_path
    index_path = _index_path(repo)
    index_path.parent.mkdir(parents=True)
    db = lancedb.connect(str(index_path))
    db.create_table(
        TABLE_NAME,
        data=[
            {
                "module_path": "a.py",
                "symbol_name": "foo",
                "start_line": 1,
                "end_line": 2,
                "language": "python",
                "imports": [],
                "text": "def foo(): pass",
                "chunk_hash": "abc",
                "vector": [0.1] * 1536,
            }
        ],
    )

    with patch("aletheore.search_index.embed_texts", return_value=[[0.0] * 768]):
        with pytest.raises(IndexDimensionMismatchError, match="1536.*768|768.*1536"):
            search_index(repo, "where is foo")


def test_search_index_embeds_the_query_hosted_when_a_token_exists(tmp_path):
    """A hosted-built index searched with a query embedded by the local
    provider compares two unrelated vector spaces - previously caught only
    when the two providers' dimensions happened to differ (OpenAI 1536 vs
    local nomic 768). Two providers sharing a dimension (jina and nomic are
    both 768) would pass the dimension guard while still returning nonsense
    rankings, so the query must choose hosted-vs-local the same way the
    index build does, not default to local unconditionally."""
    from aletheore.search_index import TABLE_NAME, _index_path
    import lancedb

    repo = tmp_path
    index_path = _index_path(repo)
    index_path.parent.mkdir(parents=True)
    db = lancedb.connect(str(index_path))
    db.create_table(
        TABLE_NAME,
        data=[
            {
                "module_path": "a.py",
                "symbol_name": "foo",
                "start_line": 1,
                "end_line": 2,
                "language": "python",
                "imports": [],
                "text": "def foo(): pass",
                "chunk_hash": "abc",
                "vector": [0.1] * 768,
            }
        ],
    )

    http = MagicMock()
    http.post.return_value = _hosted_response(200, {"vectors": [[0.2] * 768]})

    with patch("aletheore.search_index.get_api_key", return_value="tok"), \
         patch("aletheore.search_index.httpx.Client", return_value=http), \
         patch("aletheore.search_index.embed_texts") as local:
        search_index(repo, "where is foo")

    http.post.assert_called_once()
    local.assert_not_called()


@patch("aletheore.search_index.embed_texts")
def test_search_index_returns_ranked_results(mock_embed_texts, tmp_path):
    (tmp_path / "auth.py").write_text("def login():\n    return True\n")
    (tmp_path / "math.py").write_text("def add(a, b):\n    return a + b\n")
    evidence = {
        "repository": {
            "modules": [
                {
                    "path": "auth.py",
                    "language": "python",
                    "symbols": {
                        "functions": [{"name": "login", "start_line": 1, "end_line": 2}],
                        "classes": [],
                    },
                },
                {
                    "path": "math.py",
                    "language": "python",
                    "symbols": {
                        "functions": [{"name": "add", "start_line": 1, "end_line": 2}],
                        "classes": [],
                    },
                },
            ]
        }
    }
    mock_embed_texts.side_effect = [[[0.9, 0.1], [0.1, 0.9]], [[0.85, 0.15]]]

    build_index(tmp_path, evidence)
    results = search_index(tmp_path, "how does authentication work", k=1)

    assert len(results) == 1
    assert results[0]["module_path"] == "auth.py"
    assert results[0]["symbol_name"] == "login"
    assert "score" in results[0]


def test_build_chunks_excludes_test_files(tmp_path):
    """Tests were 61% of this repo's index and took 64% of top-5 result
    slots, because a test shares its subject's identifiers while
    outnumbering it. Excluding them moved top-5 retrieval from 45% to 68%."""
    for path in ("tests/test_app.py", "app_test.py", "conftest.py", "spec/thing.py", "src/app.py"):
        full = tmp_path / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text("def f():\n    return 1\n")

    evidence = {"repository": {"modules": [
        {"path": p, "language": "python",
         "symbols": {"functions": [{"name": "f", "start_line": 1, "end_line": 2}], "classes": []}}
        for p in ("tests/test_app.py", "app_test.py", "conftest.py", "spec/thing.py", "src/app.py")
    ]}}

    indexed = {c["module_path"] for c in build_chunks(evidence, tmp_path)}
    assert indexed == {"src/app.py"}


def test_module_chunk_head_is_bounded(tmp_path):
    """A file with a huge constant table before its first function must not
    produce one enormous chunk that matches every query."""
    body = "\n".join(f"CONST_{i} = {i}" for i in range(500))
    (tmp_path / "big.py").write_text(f"{body}\ndef f():\n    return 1\n")
    evidence = _evidence_with_module("big.py", [{"name": "f", "start_line": 501, "end_line": 502}])

    module_chunk = build_chunks(evidence, tmp_path)[0]

    assert module_chunk["symbol_name"] is None
    assert module_chunk["end_line"] == MODULE_CHUNK_MAX_LINES


def test_search_caps_chunks_per_file_and_backfills(tmp_path):
    """A large class-per-file has dozens of plausibly-related symbol chunks
    and can take every slot, leaving the answering file invisible. Measured
    on Flask: app.py + sansio/app.py were 16% of chunks and took three of
    four top-5 misses, and one query returned sansio/blueprints.py twice.

    The displaced slots must be backfilled from lower-ranked candidates,
    which is why the search over-fetches before thinning.
    """
    hoggish = [
        {"module_path": "big.py", "symbol_name": f"f{i}", "start_line": i, "end_line": i,
         "language": "python", "text": f"f{i}", "_distance": 0.1 + i / 1000}
        for i in range(10)
    ]
    others = [
        {"module_path": f"other{i}.py", "symbol_name": "g", "start_line": 1, "end_line": 1,
         "language": "python", "text": "g", "_distance": 0.5 + i / 1000}
        for i in range(5)
    ]
    table = MagicMock()
    table.schema.field.return_value.type.list_size = 1
    table.search.return_value.limit.return_value.to_list.return_value = hoggish + others

    with patch("aletheore.search_index.open_index", return_value=table), \
         patch("aletheore.search_index.embed_texts", return_value=[[0.0]]):
        results = search_index(tmp_path, "anything", k=5)

    paths = [r["module_path"] for r in results]
    assert paths.count("big.py") == MAX_CHUNKS_PER_FILE
    # Slots freed by the cap are backfilled rather than left short.
    assert len(results) == 5
    assert paths == ["big.py", "big.py", "other0.py", "other1.py", "other2.py"]


def test_embed_in_batches_splits_large_inputs():
    """One request for the whole repo is what this did before, and it fails:
    Ollama returned `Post "/tokenize": EOF` on a 1,535-chunk repo while 634
    and 510 succeeded, so indexing died outright on ordinary repositories."""
    calls = []

    def fake_embed(texts):
        calls.append(len(texts))
        return [[0.0]] * len(texts)

    with patch("aletheore.search_index.embed_texts", side_effect=fake_embed):
        vectors, _ = _embed_in_batches([f"t{i}" for i in range(450)], batch_size=200)

    assert calls == [200, 200, 50]
    assert len(vectors) == 450


def test_embed_in_batches_reports_cumulative_progress_after_each_batch():
    # A large repo can need hundreds of sequential batches (thrift: 553 at
    # the old char cap) with no other feedback during a run that can take
    # over an hour - on_progress is what a caller wires to a real progress
    # indicator instead of silence.
    def fake_embed(texts):
        return [[0.0]] * len(texts)

    calls = []
    with patch("aletheore.search_index.embed_texts", side_effect=fake_embed):
        _embed_in_batches(
            [f"t{i}" for i in range(450)],
            batch_size=200,
            on_progress=lambda done, total: calls.append((done, total)),
        )

    assert calls == [(200, 450), (400, 450), (450, 450)]


def test_embed_in_batches_on_progress_defaults_to_silent():
    # None by default - existing callers (MCP, watch mode) see no behavior
    # change from adding this parameter.
    def fake_embed(texts):
        return [[0.0]] * len(texts)

    with patch("aletheore.search_index.embed_texts", side_effect=fake_embed):
        vectors, _ = _embed_in_batches([f"t{i}" for i in range(10)], batch_size=200)

    assert len(vectors) == 10


def test_embed_in_batches_preserves_order_with_parallel_completion(monkeypatch):
    """Vectors must be returned in input order even when workers complete
    out of order. Synchronize the first two parallel workers so this does not
    depend on scheduler timing."""
    import threading
    import time as time_mod

    monkeypatch.setenv("ALETHEORE_EMBED_WORKERS", "2")
    order: list[int] = []
    first_two_started = threading.Barrier(2)

    def fake_embed(texts):
        # texts contain strings like "t0", "t1", etc. - extract the index.
        idx = int(texts[0][1:])
        if idx in (1, 2):
            first_two_started.wait(timeout=5)
            if idx == 1:
                time_mod.sleep(0.02)
        order.append(idx)
        return [[float(idx)]] * len(texts)

    with patch("aletheore.search_index.embed_texts", side_effect=fake_embed):
        vectors, _ = _embed_in_batches(
            [f"t{i}" for i in range(10)],
            batch_size=1,
        )

    # Results must be in input order (0, 1, 2, ...), not completion order.
    assert len(vectors) == 10
    for i, vec in enumerate(vectors):
        assert vec == [float(i)], f"vector {i} out of order: {vec}"
    # Completion order should be different (reverse) to prove parallelism worked.
    assert order != list(range(10)), "batches completed sequentially, not in parallel"


def test_embed_in_batches_progress_monotone_and_ends_at_total():
    """on_progress must be called with a monotonically increasing count
    that ends exactly at total."""
    import time

    progress_calls: list[tuple[int, int]] = []

    def fake_embed(texts):
        time.sleep(0.005)  # Small delay to ensure parallel execution.
        return [[0.0]] * len(texts)

    with patch("aletheore.search_index.embed_texts", side_effect=fake_embed):
        _embed_in_batches(
            [f"t{i}" for i in range(20)],
            batch_size=5,
            on_progress=lambda done, total: progress_calls.append((done, total)),
        )

    counts = [done for done, total in progress_calls]
    totals = [total for done, total in progress_calls]
    assert totals == [20] * len(progress_calls), "total must be constant"
    assert counts == sorted(counts), "progress must be monotone increasing"
    assert counts[-1] == 20, "final count must equal total"
    # Should have calls after first batch (5), then after each of 3 remaining batches (10, 15, 20).
    assert counts == [5, 10, 15, 20]


def test_embed_in_batches_hosted_failure_first_batch_falls_back_local(monkeypatch):
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    """If hosted fails on the first batch (before any vectors embedded),
    fall back to local for the entire remaining set with correct length."""
    http = MagicMock()
    http.post.return_value = _hosted_response(402, {"detail": "requires a paid plan"})
    local_calls: list[list[str]] = []

    def fake_local_embed(texts):
        local_calls.append(list(texts))
        return [[0.0] * 768] * len(texts)

    texts = [f"t{i}" for i in range(10)]

    with patch("aletheore.search_index.get_api_key", return_value="tok"), \
         patch("aletheore.search_index.httpx.Client", return_value=http), \
         patch("aletheore.search_index.embed_texts", side_effect=fake_local_embed):
        vectors, embedder = _embed_in_batches(texts, batch_size=3, already_consented=True)

    assert len(vectors) == 10
    assert embedder == f"local:{search_index_module.DEFAULT_EMBEDDING_MODEL}"
    # All texts embedded exactly once via local path (order may vary due to parallelism).
    flat_local = [t for batch in local_calls for t in batch]
    assert sorted(flat_local) == sorted(texts)
    assert len(flat_local) == len(texts)


def test_hosted_first_batch_fallback_reslices_token_limited_remaining_batches(monkeypatch):
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    texts = [f"t{i}" for i in range(10)]
    local_calls: list[list[str]] = []

    def fake_local_embed(batch):
        local_calls.append(list(batch))
        return [[0.0] * 768] * len(batch)

    # Simulate the hosted tokenizer producing a short first span followed by
    # a large token-bounded span. The local provider only has the count-based
    # batch contract and must receive batches of at most batch_size.
    with patch("aletheore.search_index.get_api_key", return_value="tok"), patch(
        "aletheore.search_index.embed_texts_hosted",
        side_effect=HostedEmbeddingUnavailableError("hosted unavailable"),
    ), patch(
        "aletheore.search_index._hosted_batches", return_value=[(0, 1), (1, 10)]
    ), patch("aletheore.search_index.embed_texts", side_effect=fake_local_embed):
        vectors, _ = _embed_in_batches(texts, batch_size=3, already_consented=True)

    assert len(vectors) == len(texts)
    assert all(len(batch) <= 3 for batch in local_calls)
    assert [item for batch in local_calls for item in batch] == texts


def test_embed_in_batches_hosted_failure_mid_run_raises(monkeypatch):
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    """If hosted fails after at least one batch succeeded, raise the error
    rather than mixing providers."""
    http = MagicMock()
    http.post.side_effect = [
        _hosted_response(200, {"vectors": [[0.1] * 1536] * 2}),  # First batch succeeds
        _hosted_response(502, {"detail": "provider down"}),      # Second batch fails
    ]

    with patch("aletheore.search_index.get_api_key", return_value="tok"), \
         patch("aletheore.search_index.httpx.Client", return_value=http), \
         patch("aletheore.search_index.embed_texts") as local, \
         pytest.raises(HostedEmbeddingUnavailableError):
        _embed_in_batches(["a", "b", "c", "d"], batch_size=2, already_consented=True)

    local.assert_not_called()


def test_embed_in_batches_cancels_pending_on_error(monkeypatch):
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    """If a parallel batch fails, pending futures are cancelled, not waited on."""
    import threading
    import time

    call_count = 0
    lock = threading.Lock()

    def fake_embed(texts):
        nonlocal call_count
        with lock:
            call_count += 1
            current = call_count
        # Fail on the second call (first parallel batch after the first sequential one).
        if current == 2:
            raise RuntimeError("simulated failure")
        time.sleep(0.1)  # Would run long if not cancelled.
        return [[0.0]] * len(texts)

    with patch("aletheore.search_index.embed_texts", side_effect=fake_embed):
        with pytest.raises(RuntimeError, match="simulated failure"):
            _embed_in_batches([f"t{i}" for i in range(10)], batch_size=2, already_consented=True)

    # Without cancellation: all 5 batches would run (1 sequential + 4 parallel).
    # With cancellation: at most 4 calls (1 sequential + up to 3 parallel due to
    # race between failure detection and worker picking up next task).
    # Key assertion: not all 5 batches ran.
    assert call_count < 5, f"too many embed calls ({call_count}), pending futures not cancelled"


def test_embed_in_batches_worker_count_from_env(monkeypatch):
    """Worker count respects ALETHEORE_EMBED_WORKERS env var."""
    import time
    monkeypatch.setenv("ALETHEORE_EMBED_WORKERS", "7")
    def fake_embed(texts):
        # Capture the active thread count by checking ThreadPoolExecutor's
        # internal state is not directly accessible, so we infer from timing.
        # Instead, just verify the function runs without error with the env.
        time.sleep(0.01)
        return [[0.0]] * len(texts)

    with patch("aletheore.search_index.embed_texts", side_effect=fake_embed):
        vectors, _ = _embed_in_batches(
            [f"t{i}" for i in range(20)],
            batch_size=5,
        )
    assert len(vectors) == 20


def test_embed_in_batches_empty_input_returns_empty():
    """Empty input returns empty vectors without calling embed fn."""
    with patch("aletheore.search_index.embed_texts") as mock_embed:
        vectors, embedder = _embed_in_batches([])
    assert vectors == []
    assert embedder == f"local:{search_index_module.DEFAULT_EMBEDDING_MODEL}"
    mock_embed.assert_not_called()


def test_rrf_fuse_ranks_a_chunk_found_by_both_retrievers_first():
    """Fusion is on rank, not score: vector search returns an L2 distance and
    full-text a BM25 relevance, on different scales with opposite polarity."""
    def chunk(path, name):
        return {"module_path": path, "symbol_name": name, "start_line": 1}

    both = chunk("shared.py", "f")
    fused = _rrf_fuse(
        [chunk("vec_only.py", "a"), both],
        [chunk("fts_only.py", "b"), both],
    )

    # Agreed-on chunk outranks either retriever's own first pick.
    assert (fused[0]["module_path"], fused[0]["symbol_name"]) == ("shared.py", "f")
    assert {c["module_path"] for c in fused} == {"shared.py", "vec_only.py", "fts_only.py"}


def test_rrf_fuse_preserves_the_vector_distance_on_a_dual_matched_hit():
    """Regression test for docs/audits/Claude_Audit.md finding #18: fusion
    used to write by_key[key] = hit unconditionally, so a chunk found by
    both retrievers ended up holding whichever retriever's dict was
    processed last (text_hits, which carries _score but not _distance) -
    silently losing the vector hit's _distance field entirely. search_index
    then returned "score": None for exactly this case, and answer_question's
    `results[0]["score"] > confidence_threshold` crashed with a TypeError on
    its own best-case match. Fusion must preserve fields from both hits."""
    def chunk(path, name, **extra):
        return {"module_path": path, "symbol_name": name, "start_line": 1, **extra}

    vector_hit = chunk("shared.py", "f", _distance=0.12)
    text_hit = chunk("shared.py", "f", _score=8.5)

    fused = _rrf_fuse([vector_hit], [text_hit])

    assert len(fused) == 1
    assert fused[0]["_distance"] == 0.12
    assert fused[0]["_score"] == 8.5


def test_rrf_fuse_demotes_a_declaration_only_hit_below_an_implementation():
    """A demotion, not an exclusion: slimphp/Slim's interfaces displaced the
    correct implementation on 4 of 6 misses by simply outranking it. Ranked
    #1 by both retrievers, the interface chunk should lose to an
    implementation chunk ranked #2 by both once the penalty applies."""
    def chunk(path, name, is_declaration_only=False):
        return {
            "module_path": path, "symbol_name": name, "start_line": 1,
            "is_declaration_only": is_declaration_only,
        }

    interface_hit = chunk("Interfaces/RouteInterface.php", "match", is_declaration_only=True)
    impl_hit = chunk("Routing/RouteResolver.php", "resolve")

    fused = _rrf_fuse(
        [interface_hit, impl_hit],
        [interface_hit, impl_hit],
    )

    assert fused[0]["module_path"] == "Routing/RouteResolver.php"


def test_rrf_fuse_still_surfaces_a_declaration_only_hit_when_nothing_else_matches():
    """Unlike a test path, which build_chunks excludes outright, an
    interface is legitimately the answer to "where is the contract for X
    defined?" - it must still come back when it's the only match."""
    def chunk(path, name, is_declaration_only=False):
        return {
            "module_path": path, "symbol_name": name, "start_line": 1,
            "is_declaration_only": is_declaration_only,
        }

    only_hit = chunk("Interfaces/RouteInterface.php", "match", is_declaration_only=True)

    fused = _rrf_fuse([only_hit], [only_hit])

    assert len(fused) == 1
    assert fused[0]["module_path"] == "Interfaces/RouteInterface.php"


def test_is_declaration_only_file_detects_a_php_interface():
    assert _is_declaration_only_file(
        "src/RouteInterface.php", "php", "<?php\ninterface RouteInterface\n{\n    public function match();\n}\n"
    )


def test_is_declaration_only_file_does_not_flag_a_php_class():
    assert not _is_declaration_only_file(
        "src/Route.php", "php", "<?php\nclass Route\n{\n    public function match() { return true; }\n}\n"
    )


def test_is_declaration_only_file_detects_a_java_interface():
    assert _is_declaration_only_file(
        "src/RouteInterface.java", "java",
        "public interface RouteInterface {\n    boolean match();\n}\n",
    )


def test_is_declaration_only_file_does_not_flag_a_java_file_mixing_interface_and_class():
    """AutoMapper's Mapper.cs shape, reproduced in Java: a small interface
    paired with the real concrete implementation in the same file. The old
    whole-file regex flagged the file on the interface line alone, demoting
    the concrete class's own chunks along with it - measured to cost
    AutoMapper 6.7 points of top-5 (see CHANGELOG 0.8.10)."""
    assert not _is_declaration_only_file(
        "src/Mapper.java", "java",
        "public interface IMapper {\n    Object map();\n}\n"
        "public class Mapper implements IMapper {\n"
        "    public Object map() { return doMap(); }\n"
        "    private Object doMap() { return null; }\n"
        "}\n",
    )


def test_is_declaration_only_file_does_not_flag_a_csharp_file_mixing_interface_and_class():
    assert not _is_declaration_only_file(
        "Mapper.cs", "csharp",
        "public interface IMapper {\n    object Map();\n}\n"
        "public class Mapper : IMapper {\n"
        "    public object Map() { return DoMap(); }\n"
        "    private object DoMap() { return null; }\n"
        "}\n",
    )


def test_is_declaration_only_file_still_flags_an_interface_paired_only_with_an_abstract_class():
    # Batch 5 finding 9: _JAVA_CSHARP_CLASS_DECL's modifier alternation
    # included "abstract", so an interface-plus-abstract-class file (no
    # concrete/instantiable implementation at all - functionally still pure
    # contract) was treated identically to a file with a genuine concrete
    # class, contradicting this fix's own stated intent: "demote a Java/C#
    # file only when it has no CONCRETE class alongside its interface."
    assert _is_declaration_only_file(
        "Shape.java", "java",
        "public interface Shape {\n    double area();\n}\n"
        "public abstract class AbstractShape implements Shape {\n"
        "    public abstract double area();\n"
        "    public String describe() { return \"shape\"; }\n"
        "}\n",
    )


def test_is_declaration_only_file_detects_path_under_an_interfaces_directory():
    # Path-level signal alone, regardless of language or content - a PHP,
    # Java, or C# codebase commonly puts every interface under one of these
    # directories.
    assert _is_declaration_only_file("src/Interfaces/RouteInterface.php", "php", "")
    assert _is_declaration_only_file("src/Contracts/Repository.php", "php", "")


def test_is_declaration_only_file_detects_a_typescript_declaration_file():
    assert _is_declaration_only_file("types.d.ts", "typescript", "")


def test_is_declaration_only_file_detects_a_typescript_file_with_only_types():
    """colinhacks/zod's enumUtil.ts: entirely `type X = ...` declarations
    inside a namespace, no function or class at all."""
    assert _is_declaration_only_file(
        "enumUtil.ts", "typescript",
        "export namespace EnumUtil {\n  export type Values<T> = T[keyof T];\n}\n",
    )


def test_is_declaration_only_file_does_not_flag_a_typescript_file_with_an_implementation():
    assert not _is_declaration_only_file(
        "route.ts", "typescript",
        "export interface Route {\n  match(): boolean;\n}\n\n"
        "export function createRoute(): Route {\n  return { match: () => true };\n}\n",
    )


@pytest.mark.parametrize("language, suffix", [("java", ".java"), ("csharp", ".cs")])
def test_is_declaration_only_file_does_not_flag_mixed_interface_and_implementation(language, suffix):
    assert not _is_declaration_only_file(
        f"src/Mapper{suffix}", language,
        "interface Contract { void map(); }\n"
        "public class Mapper { public void map() {} }\n",
    )


@pytest.mark.parametrize("language, suffix", [("java", ".java"), ("csharp", ".cs")])
def test_is_declaration_only_file_does_not_flag_default_interface_method(language, suffix):
    assert not _is_declaration_only_file(
        f"src/Contract{suffix}", language,
        "interface Contract { default void map() {} }\n",
    )


def test_is_declaration_only_file_detects_a_rust_trait_with_no_default_bodies():
    assert _is_declaration_only_file(
        "resolver.rs", "rust", "pub trait Resolver {\n    fn resolve(&self) -> bool;\n}\n"
    )


def test_is_declaration_only_file_does_not_flag_a_rust_trait_with_a_default_body():
    assert not _is_declaration_only_file(
        "resolver.rs", "rust",
        "pub trait Resolver {\n    fn resolve(&self) -> bool { true }\n}\n",
    )


def test_is_declaration_only_file_detects_a_cpp_header_with_only_prototypes():
    assert _is_declaration_only_file(
        "resolver.h", "cpp", "class Resolver {\npublic:\n    bool resolve();\n};\n"
    )


def test_is_declaration_only_file_does_not_flag_a_cpp_header_with_a_defined_method():
    assert not _is_declaration_only_file(
        "resolver.h", "cpp",
        "class Resolver {\npublic:\n    bool resolve() { return true; }\n};\n",
    )


def test_is_declaration_only_file_does_not_flag_a_php_abstract_class():
    """Deliberately out of scope: unlike `interface`, PHP's `abstract class`
    routinely mixes abstract and fully-implemented methods."""
    assert not _is_declaration_only_file(
        "Base.php", "php",
        "<?php\nabstract class Base\n{\n    abstract public function match();\n"
        "    public function helper() { return true; }\n}\n",
    )


def test_build_chunks_tags_a_php_interface_files_chunks_as_declaration_only(tmp_path):
    (tmp_path / "RouteInterface.php").write_text(
        "<?php\ninterface RouteInterface\n{\n    public function match();\n}\n"
    )
    evidence = _evidence_with_module(
        "RouteInterface.php",
        functions=[{"name": "match", "start_line": 3, "end_line": 3}],
    )
    evidence["repository"]["modules"][0]["language"] = "php"

    chunks = build_chunks(evidence, tmp_path)

    assert chunks
    assert all(c["is_declaration_only"] for c in chunks)


def test_build_chunks_tags_a_barrel_files_chunks_as_barrel_file(tmp_path):
    (tmp_path / "index.ts").write_text(
        "export { a } from './a';\nexport { b } from './b';\n"
    )
    modules = [{
        "path": "index.ts",
        "language": "typescript",
        "imports": [f"mod{i}" for i in range(20)],
        "symbols": {"functions": [], "classes": []},
    }]
    evidence = {"repository": {"modules": modules}}

    chunks = build_chunks(evidence, tmp_path)

    assert chunks
    assert all(c["is_barrel_file"] for c in chunks)


def test_build_chunks_does_not_tag_an_ordinary_files_chunks_as_barrel_file(tmp_path):
    (tmp_path / "app.py").write_text("x = 1\ndef greet():\n    return 'hi'\n")
    evidence = _evidence_with_module(
        "app.py", [{"name": "greet", "start_line": 2, "end_line": 3}]
    )

    chunks = build_chunks(evidence, tmp_path)

    assert chunks
    assert not any(c["is_barrel_file"] for c in chunks)


def test_build_chunks_drops_a_banner_repeated_across_many_files_even_if_no_regex_catches_it(
    tmp_path,
):
    """The durable backstop: a context string shared by more than
    _BOILERPLATE_MIN_REPEAT_COUNT files is boilerplate by definition,
    regardless of whether any regex above recognizes its shape. A repo
    where every file opens with an identical banner comment must produce
    empty file context, not the banner."""
    banner = "/**\n * Totally Unrecognized Proprietary Banner Text\n */\n"
    modules = []
    for i in range(4):
        name = f"file{i}.js"
        (tmp_path / name).write_text(f"{banner}function fn{i}() {{ return {i}; }}\n")
        modules.append({
            "path": name,
            "language": "javascript",
            "symbols": {
                "functions": [{"name": f"fn{i}", "start_line": 4, "end_line": 4}],
                "classes": [],
            },
        })
    evidence = {"repository": {"modules": modules}}

    chunks = build_chunks(evidence, tmp_path)

    symbol_chunks = [c for c in chunks if c["symbol_name"] is not None]
    assert symbol_chunks
    assert all("[file]" not in c["text"] for c in symbol_chunks)
    assert all("Unrecognized Proprietary Banner" not in c["text"] for c in symbol_chunks)


def test_build_chunks_keeps_a_context_shared_by_only_a_couple_of_files(tmp_path):
    """The frequency guard must not fire on ordinary, small-scale
    coincidence - only real repo-wide boilerplate.

    Both files declare the same `handle`, so the context has a tie to break
    and is attached at all; the assertion here is about the frequency guard,
    not about the ambiguity gate.
    """
    (tmp_path / "a.js").write_text(
        "/** Handles the request pipeline. */\nfunction handle() { return 1; }\n"
    )
    (tmp_path / "b.js").write_text(
        "/** Handles the request pipeline. */\nfunction handle() { return 2; }\n"
    )
    evidence = {
        "repository": {
            "modules": [
                {
                    "path": "a.js", "language": "javascript",
                    "symbols": {"functions": [{"name": "handle", "start_line": 2, "end_line": 2}], "classes": []},
                },
                {
                    "path": "b.js", "language": "javascript",
                    "symbols": {"functions": [{"name": "handle", "start_line": 2, "end_line": 2}], "classes": []},
                },
            ]
        }
    }

    chunks = build_chunks(evidence, tmp_path)

    symbol_chunks = [c for c in chunks if c["symbol_name"] is not None]
    assert symbol_chunks
    assert all("Handles the request pipeline" in c["text"] for c in symbol_chunks)


def test_primary_symbol_docstring_matches_the_class_named_after_the_file():
    classes = [
        {"name": "Unrelated", "docstring": "Not this one."},
        {"name": "CallableResolver", "docstring": "Resolves a callable from any string form."},
    ]
    assert _primary_symbol_docstring("Handlers/CallableResolver.php", classes) == (
        "Resolves a callable from any string form."
    )


def test_primary_symbol_docstring_returns_empty_when_no_class_matches_the_stem():
    classes = [{"name": "Unrelated", "docstring": "Not this one."}]
    assert _primary_symbol_docstring("Handlers/CallableResolver.php", classes) == ""


def test_primary_symbol_docstring_returns_empty_when_the_matching_class_has_no_docstring():
    classes = [{"name": "CallableResolver", "docstring": None}]
    assert _primary_symbol_docstring("Handlers/CallableResolver.php", classes) == ""


def test_build_chunks_falls_back_to_the_primary_symbols_docstring_when_the_file_has_no_header(
    tmp_path,
):
    """slimphp/Slim's CallableResolver.php goes straight from
    declare(strict_types=1) to namespace to use - no header comment at
    all - while the four sibling __invoke methods it's competing against
    for "something invokable" all sit in files WITH a header. The correct
    answer must not be the only candidate with no [file] context.

    A second file declaring the same `resolve` name supplies the tie the
    context exists to break; without one there is nothing to disambiguate
    and the context is withheld by design - see the unique-symbol test
    below."""
    (tmp_path / "CallableResolver.php").write_text(
        "<?php\ndeclare(strict_types=1);\n\nnamespace Slim\\Handlers;\n\nuse Closure;\n\n"
        "class CallableResolver\n{\n    public function resolve($toResolve) {}\n}\n"
    )
    (tmp_path / "Other.php").write_text(
        "<?php\n/** Something else entirely. */\n\nnamespace Slim;\n\n"
        "class Other\n{\n    public function resolve($thing) {}\n}\n"
    )
    evidence = {
        "repository": {
            "modules": [
                {
                    "path": "CallableResolver.php",
                    "language": "php",
                    "symbols": {
                        "functions": [
                            {"name": "resolve", "start_line": 9, "end_line": 9}
                        ],
                        "classes": [
                            {
                                "name": "CallableResolver",
                                "start_line": 8, "end_line": 10,
                                "docstring": "Resolves a callable given as a string into something invokable.",
                            }
                        ],
                    },
                },
                {
                    "path": "Other.php",
                    "language": "php",
                    "symbols": {
                        "functions": [
                            {"name": "resolve", "start_line": 8, "end_line": 8}
                        ],
                        "classes": [
                            {"name": "Other", "start_line": 6, "end_line": 9, "docstring": ""}
                        ],
                    },
                },
            ]
        }
    }

    chunks = build_chunks(evidence, tmp_path)

    resolve_chunk = next(c for c in chunks if c["symbol_name"] == "resolve")
    assert "[file] Resolves a callable given as a string into something invokable." in resolve_chunk["text"]


def test_build_chunks_does_not_use_the_fallback_when_the_file_already_has_a_header(tmp_path):
    (tmp_path / "Strategy.php").write_text(
        "<?php\n/** Default route callback strategy. */\n\nnamespace Slim;\n\n"
        "class Strategy\n{\n    public function __invoke() {}\n}\n"
    )
    (tmp_path / "OtherStrategy.php").write_text(
        "<?php\n/** Another strategy. */\n\nnamespace Slim;\n\n"
        "class OtherStrategy\n{\n    public function __invoke() {}\n}\n"
    )
    evidence = {
        "repository": {
            "modules": [
                {
                    "path": "Strategy.php",
                    "language": "php",
                    "symbols": {
                        "functions": [{"name": "__invoke", "start_line": 8, "end_line": 8}],
                        "classes": [
                            {
                                "name": "Strategy",
                                "start_line": 6, "end_line": 9,
                                "docstring": "This docstring must not win - the file header wins.",
                            }
                        ],
                    },
                },
                {
                    "path": "OtherStrategy.php",
                    "language": "php",
                    "symbols": {
                        "functions": [{"name": "__invoke", "start_line": 8, "end_line": 8}],
                        "classes": [
                            {
                                "name": "OtherStrategy",
                                "start_line": 6, "end_line": 9, "docstring": "",
                            }
                        ],
                    },
                },
            ]
        }
    }

    chunks = build_chunks(evidence, tmp_path)

    invoke_chunk = next(
        c for c in chunks
        if c["symbol_name"] == "__invoke" and c["module_path"] == "Strategy.php"
    )
    assert "Default route callback strategy" in invoke_chunk["text"]
    assert "must not win" not in invoke_chunk["text"]


def test_build_chunks_withholds_file_context_from_a_symbol_unique_to_one_file(tmp_path):
    """A name declared in only one file has no tie to break.

    Spending the context on it anyway repeats the same sentence across every
    chunk of the file and dilutes each symbol's own text - measured at 3.1
    points of top-1 on pallets/flask and 6.7 of top-3 on gin-gonic/gin.
    """
    (tmp_path / "sessions.py").write_text(
        '"""Signed-cookie session support."""\n\n'
        "def open_session(app, request):\n    return None\n"
    )
    evidence = {
        "repository": {
            "modules": [
                {
                    "path": "sessions.py",
                    "language": "python",
                    "symbols": {
                        "functions": [
                            {"name": "open_session", "start_line": 3, "end_line": 4}
                        ],
                        "classes": [],
                    },
                }
            ]
        }
    }

    chunks = build_chunks(evidence, tmp_path)

    symbol_chunk = next(c for c in chunks if c["symbol_name"] == "open_session")
    assert "[file]" not in symbol_chunk["text"]


def test_build_chunks_attaches_file_context_to_a_name_shared_across_files(tmp_path):
    """serde declares `deserialize` in 57 files; that is the tie the
    context is for, and it is where it measurably pays - serde's top-1 is
    53.3% with the context and 33.3% without it."""
    for name in ("de.py", "ser.py"):
        (tmp_path / name).write_text(
            f'"""Behaviour specific to {name}."""\n\n'
            "def deserialize(data):\n    return data\n"
        )
    evidence = {
        "repository": {
            "modules": [
                {
                    "path": name,
                    "language": "python",
                    "symbols": {
                        "functions": [
                            {"name": "deserialize", "start_line": 3, "end_line": 4}
                        ],
                        "classes": [],
                    },
                }
                for name in ("de.py", "ser.py")
            ]
        }
    }

    chunks = build_chunks(evidence, tmp_path)

    de_chunk = next(
        c for c in chunks
        if c["symbol_name"] == "deserialize" and c["module_path"] == "de.py"
    )
    assert "[file] Behaviour specific to de.py." in de_chunk["text"]


def test_fts_failure_degrades_to_vector_only(tmp_path):
    """An index built before full-text existed has no text_idx, and a query
    full of punctuation can be rejected by the tokenizer. Neither is worth
    losing search over."""
    table = MagicMock()
    table.schema.field.return_value.type.list_size = 1
    table.search.return_value.limit.return_value.to_list.return_value = [
        {"module_path": "a.py", "symbol_name": "f", "start_line": 1, "end_line": 2,
         "language": "python", "imports": [], "text": "x", "_distance": 0.1}
    ]

    def search(arg, query_type=None):
        if query_type == "fts":
            raise RuntimeError("no fts index")
        return table.search.return_value

    table.search.side_effect = search

    with patch("aletheore.search_index.open_index", return_value=table), \
         patch("aletheore.search_index.embed_texts", return_value=[[0.0]]):
        results = search_index(tmp_path, "anything", k=5)

    assert [r["module_path"] for r in results] == ["a.py"]


def test_language_filter_is_escaped_before_reaching_the_where_clause():
    """The value arrives from an MCP tool argument, so it is caller-supplied
    even when the caller is an agent rather than a person."""
    assert _escape_sql_literal("python") == "python"
    assert _escape_sql_literal("python' OR '1'='1") == "python'' OR ''1''=''1"


def test_fts_candidates_applies_language_as_a_pre_filter():
    """Regression: the fts side used to have no language parameter at all,
    so a minority language's hits filled most of the over-fetched limit and
    were only discarded after fusion - exactly the situation a pre-filter
    exists to avoid. Must match the vector side's own where clause."""
    table = MagicMock()
    fts_query = table.search.return_value.limit.return_value
    fts_query.where.return_value.to_list.return_value = [
        {"module_path": "a.py", "symbol_name": "f", "start_line": 1, "end_line": 2,
         "language": "python", "imports": [], "text": "x"}
    ]

    results = _fts_candidates(table, "anything", 20, language="python")

    fts_query.where.assert_called_once_with("language = 'python'")
    assert results == fts_query.where.return_value.to_list.return_value


def test_fts_candidates_skips_the_where_clause_without_a_language():
    table = MagicMock()
    table.search.return_value.limit.return_value.to_list.return_value = []

    _fts_candidates(table, "anything", 20)

    table.search.return_value.limit.return_value.where.assert_not_called()


def test_search_index_filters_both_retrievers_by_language(tmp_path):
    """End-to-end version of the two tests above: search_index must pass the
    same where clause to both the vector query and the fts query, not only
    the vector one."""
    table = MagicMock()
    table.schema.field.return_value.type.list_size = 1
    chain = table.search.return_value.limit.return_value
    chain.where.return_value.to_list.return_value = [
        {"module_path": "a.py", "symbol_name": "f", "start_line": 1, "end_line": 2,
         "language": "python", "imports": [], "text": "x", "_distance": 0.1}
    ]

    with patch("aletheore.search_index.open_index", return_value=table), \
         patch("aletheore.search_index.embed_texts", return_value=[[0.0]]):
        search_index(tmp_path, "anything", k=5, language="python")

    assert chain.where.call_count == 2
    assert [c.args[0] for c in chain.where.call_args_list] == [
        "language = 'python'",
        "language = 'python'",
    ]


def test_chunks_carry_language_and_imports_from_evidence(tmp_path):
    """AIR already computed both, so attaching them is free - and it turns
    the index into something a polyglot repo can pre-filter rather than only
    rank."""
    (tmp_path / "app.py").write_text("import os\ndef f():\n    return 1\n")
    evidence = {"repository": {"modules": [{
        "path": "app.py", "language": "python", "imports": ["os.py"],
        "symbols": {"functions": [{"name": "f", "start_line": 2, "end_line": 3}], "classes": []},
    }]}}

    for chunk in build_chunks(evidence, tmp_path):
        assert chunk["language"] == "python"
        assert chunk["imports"] == ["os.py"]


def test_vendored_and_minified_files_are_not_indexed(tmp_path):
    """One minified bundle was 98% of this repo's entire embedding cost:
    tree-sitter found 271 "functions" in website/vendor/motion.js, every one
    spanning lines 1-1, so each chunk held the whole 44,883-token file and it
    was embedded 271 times. The line-based module cap is no defense against a
    file that is a single line."""
    paths = ["website/vendor/motion.js", "dist/app.bundle.js", "src/lib.min.js",
             "third_party/x.js", "src/real.js"]
    for path in paths:
        full = tmp_path / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text("function f(){return 1}\n")

    evidence = {"repository": {"modules": [
        {"path": p, "language": "javascript", "imports": [],
         "symbols": {"functions": [{"name": "f", "start_line": 1, "end_line": 1}], "classes": []}}
        for p in paths
    ]}}

    assert {c["module_path"] for c in build_chunks(evidence, tmp_path)} == {"src/real.js"}


def test_chunk_text_is_truncated_to_the_embedding_limit(tmp_path):
    """A genuinely oversized chunk must still be clipped before embedding -
    see MAX_EMBEDDING_CHARS' own comment for the real jina-tokenizer
    measurement behind its current value."""
    huge = "x = 1  # " + "y" * 40_000
    (tmp_path / "big.py").write_text(f"def f():\n    {huge}\n")
    evidence = {"repository": {"modules": [{
        "path": "big.py", "language": "python", "imports": [],
        "symbols": {"functions": [{"name": "f", "start_line": 1, "end_line": 2}], "classes": []},
    }]}}

    chunk = build_chunks(evidence, tmp_path)[-1]

    assert len(chunk["text"]) <= MAX_EMBEDDING_CHARS + len("\n... (truncated for embedding)")
    # Marked, so a reader can tell a clipped chunk from a short one.
    assert chunk["text"].endswith("... (truncated for embedding)")


def test_build_index_only_embeds_chunks_whose_text_changed(tmp_path):
    """Embedding is the entire cost of indexing - 16-80 ms per chunk against
    microseconds for everything else - so the only optimization that matters
    is not re-embedding unchanged text. Measured on this repo: editing one
    function re-embedded 1 chunk of 631, 49.8s cold to 0.76s incremental."""
    (tmp_path / "a.py").write_text("def f():\n    return 1\n")
    (tmp_path / "b.py").write_text("def g():\n    return 2\n")

    def evidence(f_body):
        (tmp_path / "a.py").write_text(f"def f():\n    return {f_body}\n")
        return {"repository": {"modules": [
            {"path": "a.py", "language": "python", "imports": [],
             "symbols": {"functions": [{"name": "f", "start_line": 1, "end_line": 2}], "classes": []}},
            {"path": "b.py", "language": "python", "imports": [],
             "symbols": {"functions": [{"name": "g", "start_line": 1, "end_line": 2}], "classes": []}},
        ]}}

    embedded: list[list[str]] = []

    def fake_embed(texts):
        embedded.append(list(texts))
        return [[float(len(t))] * 3 for t in texts]

    with patch("aletheore.search_index.embed_texts", side_effect=fake_embed):
        build_index(tmp_path, evidence(1))
        first_call_count = len(embedded[0])
        embedded.clear()
        # Same content: nothing needs re-embedding for its own sake, but one
        # probe item still runs to confirm the current provider's dimension
        # still matches what's stored - see
        # test_switching_embedding_provider_rebuilds_even_when_nothing_else_changed.
        # The point of this assertion is that it stays bounded rather than
        # scaling with corpus size, not that it is exactly zero.
        build_index(tmp_path, evidence(1))
        assert sum(len(batch) for batch in embedded) <= 1

        embedded.clear()
        build_index(tmp_path, evidence(99))

    changed = [text for batch in embedded for text in batch]
    # One symbol chunk per file; neither gets a module chunk, since both
    # start at line 1 so there is no pre-symbol head to summarise.
    assert first_call_count == 2
    # Only a.py's chunks come back; b.py is untouched and reuses its vectors.
    assert changed and all("a.py" in text for text in changed)


def test_build_index_embeds_duplicate_chunk_hash_once(tmp_path):
    shared_text = "generated boilerplate\nreturn same"
    duplicate_chunks = [
        {
            "module_path": "a.py",
            "language": "python",
            "symbol_name": "first",
            "kind": "function",
            "start_line": 1,
            "end_line": 2,
            "text": shared_text,
        },
        {
            "module_path": "b.py",
            "language": "python",
            "symbol_name": "second",
            "kind": "function",
            "start_line": 1,
            "end_line": 2,
            "text": shared_text,
        },
    ]
    embedded: list[str] = []

    def fake_embed(texts):
        embedded.extend(texts)
        return [[0.1, 0.2, 0.3] for _ in texts]

    with patch("aletheore.search_index.build_chunks", return_value=duplicate_chunks), \
         patch("aletheore.search_index.embed_texts", side_effect=fake_embed):
        build_index(tmp_path, {"repository": {"modules": []}})

    assert embedded == [shared_text]
    rows = open_index(tmp_path).to_arrow().to_pylist()
    assert len(rows) == 2
    assert {row["symbol_name"] for row in rows} == {"first", "second"}
    assert rows[0]["chunk_hash"] == rows[1]["chunk_hash"]


def test_build_index_drops_chunks_that_no_longer_exist(tmp_path):
    """The table is rewritten wholesale rather than upserted, so a deleted
    function stops being searchable. An upsert would leave it findable
    forever."""
    (tmp_path / "a.py").write_text("def f():\n    return 1\n\ndef gone():\n    return 2\n")
    two = {"repository": {"modules": [{
        "path": "a.py", "language": "python", "imports": [], "symbols": {"classes": [], "functions": [
            {"name": "f", "start_line": 1, "end_line": 2},
            {"name": "gone", "start_line": 4, "end_line": 5}]}}]}}
    one = {"repository": {"modules": [{
        "path": "a.py", "language": "python", "imports": [], "symbols": {"classes": [], "functions": [
            {"name": "f", "start_line": 1, "end_line": 2}]}}]}}

    with patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.0] * 3] * len(t)):
        build_index(tmp_path, two)
        build_index(tmp_path, one)

    names = {r["symbol_name"] for r in open_index(tmp_path).to_arrow().to_pylist()}
    assert "gone" not in names


def test_reusable_vectors_survives_an_unreadable_previous_index(tmp_path):
    """An index missing, corrupt, or written before chunk_hash existed must
    degrade to embedding everything - the old behavior - not raise."""
    assert _reusable_vectors(tmp_path / "nope.lancedb") == ({}, None)


def test_switching_embedding_provider_rebuilds_instead_of_crashing(tmp_path):
    """nomic-embed-text returns 768 dimensions and text-embedding-3-small
    returns 1536; LanceDB rejects the mix with "Vector column 'vector' has
    variable length vectors". Reproduced before this guard: index with
    Ollama, lose Ollama, and the next build crashed on the fallback.

    Re-embedding everything is also the only correct answer - vectors from
    two models are not comparable, so reusing the old ones would return
    nonsense rankings even if the write succeeded."""
    def evidence(body):
        (tmp_path / "a.py").write_text(f"def f():\n    return {body}\n")
        (tmp_path / "b.py").write_text("def g():\n    return 2\n")
        return {"repository": {"modules": [
            {"path": p, "language": "python", "imports": [],
             "symbols": {"functions": [{"name": p[0], "start_line": 1, "end_line": 2}], "classes": []}}
            for p in ("a.py", "b.py")]}}

    with patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.1] * 768] * len(t)):
        build_index(tmp_path, evidence(1))

    with patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.2] * 1536] * len(t)):
        build_index(tmp_path, evidence(99))

    rows = open_index(tmp_path).to_arrow().to_pylist()
    # b.py was unchanged, but its 768-dim vector cannot survive the switch.
    assert {len(row["vector"]) for row in rows} == {1536}
    assert len(rows) == 2


def test_switching_embedding_provider_rebuilds_even_when_nothing_else_changed(tmp_path):
    """Regression: the dimension guard used to only run when at least one
    chunk was stale, comparing against that chunk's freshly-embedded vector.
    If every chunk's hash already matched the previous index - the "rebuild,
    no changes" case the incremental-indexing commit measured at 0.2s -
    nothing got embedded to reveal the new dimension. That is precisely
    "index with Ollama, lose Ollama" with no code change in between: the
    table silently kept the old 768-dim vectors, and the next search() call
    crashed on the mismatch between the table and a freshly-embedded
    1536-dim query vector instead of degrading. A one-item probe embed now
    runs whenever a previous index exists and nothing was otherwise stale."""

    def evidence():
        (tmp_path / "a.py").write_text("def f():\n    return 1\n")
        return {"repository": {"modules": [{
            "path": "a.py", "language": "python", "imports": [],
            "symbols": {"functions": [{"name": "f", "start_line": 1, "end_line": 2}], "classes": []},
        }]}}

    with patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.1] * 768] * len(t)):
        build_index(tmp_path, evidence())

    calls = []

    def fake_embed(texts):
        calls.append(len(texts))
        return [[0.2] * 1536] * len(texts)

    # Same content as the first build - every chunk hash already matches the
    # existing index - but the provider switched underneath it.
    with patch("aletheore.search_index.embed_texts", side_effect=fake_embed):
        build_index(tmp_path, evidence())

    assert calls, "a probe embed must run to detect the provider change"
    rows = open_index(tmp_path).to_arrow().to_pylist()
    assert {len(row["vector"]) for row in rows} == {1536}


def test_build_index_does_not_reuse_vectors_from_a_different_embedder_even_when_dimensions_match(tmp_path):
    """Matching dimension is not proof of a matching vector space: Ollama's
    nomic-embed-text and the hosted jina-embeddings-v2-base-code both embed
    to 768 dimensions from unrelated vector spaces. The existing
    dimension-only reuse guard would happily reuse the local vectors below
    under a hosted rebuild, since both are 768-dim - this proves the
    embedder identity itself blocks the reuse, not just the dimension."""
    (tmp_path / "a.py").write_text("def f():\n    return 1\n")
    evidence = _evidence_with_module("a.py", [{"name": "f", "start_line": 1, "end_line": 2}])

    with patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.1] * 768] * len(t)):
        build_index(tmp_path, evidence)

    rows_before = open_index(tmp_path).to_arrow().to_pylist()
    assert rows_before[0]["vector"] == pytest.approx([0.1] * 768)

    http = MagicMock()
    http.post.return_value = _hosted_response(200, {"vectors": [[0.9] * 768]})
    with patch("aletheore.search_index.get_api_key", return_value="tok"), \
         patch("aletheore.search_index.httpx.Client", return_value=http):
        # Same content, same chunk_hash, same dimension - only the provider
        # available underneath it changed.
        build_index(tmp_path, evidence, already_consented=True)

    rows_after = open_index(tmp_path).to_arrow().to_pylist()
    assert rows_after[0]["vector"] == pytest.approx([0.9] * 768)
    assert rows_after[0]["embedder"] == "hosted:jina-embeddings-v2-base-code"


def test_reusable_vectors_returns_the_embedder_identity_stamped_in_the_index(tmp_path):
    from aletheore.search_index import _index_path

    (tmp_path / "a.py").write_text("def f():\n    return 1\n")
    evidence = _evidence_with_module("a.py", [{"name": "f", "start_line": 1, "end_line": 2}])
    with patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.1] * 768] * len(t)):
        build_index(tmp_path, evidence)

    _, embedder = _reusable_vectors(_index_path(tmp_path))
    assert embedder == f"local:{search_index_module.DEFAULT_EMBEDDING_MODEL}"


def test_search_index_raises_when_query_embedder_differs_from_the_indexs_despite_matching_dimension(tmp_path):
    """A hosted-built index (jina, 768-dim) queried by the local embedder
    (nomic, also 768-dim) must fail loudly, not silently rank against an
    unrelated vector space - the dimension-only check above cannot catch
    this because the two providers happen to share a dimension."""
    from aletheore.search_index import IndexDimensionMismatchError, TABLE_NAME, _index_path
    import lancedb

    repo = tmp_path
    index_path = _index_path(repo)
    index_path.parent.mkdir(parents=True)
    db = lancedb.connect(str(index_path))
    db.create_table(
        TABLE_NAME,
        data=[
            {
                "module_path": "a.py",
                "symbol_name": "foo",
                "start_line": 1,
                "end_line": 2,
                "language": "python",
                "imports": [],
                "text": "def foo(): pass",
                "chunk_hash": "abc",
                "vector": [0.1] * 768,
                "embedder": "hosted:jina-embeddings-v2-base-code",
            }
        ],
    )

    local_id = re.escape(f"local:{search_index_module.DEFAULT_EMBEDDING_MODEL}")
    with patch("aletheore.search_index.get_api_key", return_value=None), \
         patch("aletheore.search_index.embed_texts", return_value=[[0.0] * 768]):
        with pytest.raises(
            IndexDimensionMismatchError, match=f"hosted:jina.*{local_id}|{local_id}.*hosted:jina"
        ):
            search_index(repo, "where is foo")


def _hosted_response(status: int, payload: dict | None = None):
    response = MagicMock()
    response.status_code = status
    response.json.return_value = payload or {}
    response.reason_phrase = "Error"
    response.text = str(payload)
    response.headers = {}
    return response


def test_repo_id_is_stable_for_the_same_path(tmp_path):
    """Same repo, same value every time - it's the key the hosted rate
    limit buckets requests by, not a random tag."""
    assert _repo_id(tmp_path) == _repo_id(tmp_path)


def test_repo_id_differs_between_repos(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    assert _repo_id(tmp_path) != _repo_id(other)


def test_repo_id_never_contains_the_raw_path(tmp_path):
    """A bucket key, not a filesystem disclosure - the server should learn
    nothing about the caller's directory layout from it."""
    assert str(tmp_path) not in _repo_id(tmp_path)
    assert tmp_path.name not in _repo_id(tmp_path)


def test_embed_texts_hosted_includes_repo_id_when_given():
    http = MagicMock()
    http.post.return_value = _hosted_response(200, {"vectors": [[0.1] * 1536]})

    embed_texts_hosted(["chunk"], "tok", http_client=http, repo_id="abc123")

    assert http.post.call_args.kwargs["json"]["repo_id"] == "abc123"


def test_embed_texts_hosted_omits_repo_id_when_not_given():
    """No repo_id, no key in the body - an older server that doesn't know
    the field yet should see exactly the request it always saw."""
    http = MagicMock()
    http.post.return_value = _hosted_response(200, {"vectors": [[0.1] * 1536]})

    embed_texts_hosted(["chunk"], "tok", http_client=http)

    assert "repo_id" not in http.post.call_args.kwargs["json"]


def test_embed_texts_hosted_retries_after_a_429_and_succeeds():
    """A 429 here can be app-server's concurrency cap on jina-embed
    momentarily saturated, not a hard failure - retrying should recover
    silently rather than falling back to local embeddings or raising."""
    http = MagicMock()
    http.post.side_effect = [
        _hosted_response(429, {"detail": "embedding service at capacity - retry shortly"}),
        _hosted_response(200, {"vectors": [[0.1] * 1536]}),
    ]

    with patch("aletheore.search_index.time.sleep") as sleep:
        vectors = embed_texts_hosted(["chunk"], "tok", http_client=http)

    assert vectors == [[0.1] * 1536]
    assert http.post.call_count == 2
    sleep.assert_called_once()


def test_embed_texts_hosted_gives_up_after_repeated_429s():
    http = MagicMock()
    http.post.return_value = _hosted_response(
        429, {"detail": "embedding service at capacity - retry shortly"}
    )

    with patch("aletheore.search_index.time.sleep"):
        with pytest.raises(HostedEmbeddingUnavailableError):
            embed_texts_hosted(["chunk"], "tok", http_client=http)

    # The initial attempt plus every retry, no more.
    assert http.post.call_count == 1 + 3


def test_embed_texts_hosted_caps_the_retry_sleep_below_a_large_retry_after():
    """The hourly per-installation rate limit also returns 429 with a
    Retry-After in the thousands of seconds - retrying must not actually
    sleep anywhere near that long before giving up and falling through to
    the existing terminal behavior."""
    http = MagicMock()
    response = _hosted_response(429, {"detail": "too many embedding requests"})
    response.headers = {"Retry-After": "3600"}
    http.post.return_value = response

    with patch("aletheore.search_index.time.sleep") as sleep:
        with pytest.raises(HostedEmbeddingUnavailableError):
            embed_texts_hosted(["chunk"], "tok", http_client=http)

    assert all(call.args[0] <= 10.0 for call in sleep.call_args_list)


def test_embed_in_batches_forwards_repo_id_to_every_hosted_batch():
    http = MagicMock()
    http.post.return_value = _hosted_response(200, {"vectors": [[0.1] * 1536]})

    with patch("aletheore.search_index.get_api_key", return_value="tok"), \
         patch("aletheore.search_index.httpx.Client", return_value=http):
        _embed_in_batches(["a", "b"], batch_size=1, repo_id="repo-xyz", already_consented=True)

    assert http.post.call_count == 2
    assert all(
        call.kwargs["json"]["repo_id"] == "repo-xyz" for call in http.post.call_args_list
    )


def test_build_index_sends_the_repos_own_repo_id_to_hosted_embeddings(tmp_path):
    """End-to-end wiring check: build_index computes repo_id from the path
    it was given and it has to actually reach the wire, not just exist as a
    parameter nothing calls."""
    (tmp_path / "app.py").write_text("def greet():\n    return 'hi'\n")
    evidence = _evidence_with_module(
        "app.py", [{"name": "greet", "start_line": 1, "end_line": 2}]
    )
    http = MagicMock()
    http.post.return_value = _hosted_response(200, {"vectors": [[0.1] * 1536]})

    with patch("aletheore.search_index.get_api_key", return_value="tok"), \
         patch("aletheore.search_index.httpx.Client", return_value=http):
        build_index(tmp_path, evidence, already_consented=True)

    assert http.post.call_args.kwargs["json"]["repo_id"] == _repo_id(tmp_path)


def test_hosted_embeddings_are_preferred_when_a_token_exists():
    """Someone paying for hosted embeddings should not silently have their
    code sent to their own OpenAI account instead."""
    http = MagicMock()
    http.post.return_value = _hosted_response(200, {"vectors": [[0.1] * 1536]})

    with patch("aletheore.search_index.get_api_key", return_value="tok"), \
         patch("aletheore.search_index.httpx.Client", return_value=http), \
         patch("aletheore.search_index.embed_texts") as local:
        vectors, _ = _embed_in_batches(["chunk"], already_consented=True)

    assert len(vectors[0]) == 1536
    local.assert_not_called()
    assert http.post.call_args.kwargs["headers"]["Authorization"] == "Bearer tok"


def test_a_402_falls_back_to_local_and_says_why(capsys):
    """The gate is the server's 402. The CLI reports it rather than
    pre-judging entitlement locally."""
    http = MagicMock()
    http.post.return_value = _hosted_response(402, {"detail": "requires a paid plan"})

    with patch("aletheore.search_index.get_api_key", return_value="tok"), \
         patch("aletheore.search_index.httpx.Client", return_value=http), \
         patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.0] * 768] * len(t)):
        vectors, _ = _embed_in_batches(["chunk"], already_consented=True)

    # One vector for one input text - not two. The local fallback for the
    # batch that just failed on hosted used to also get re-queued as
    # "remaining work", so it was embedded locally a second time.
    assert len(vectors) == 1
    assert len(vectors[0]) == 768
    assert "requires a paid plan" in capsys.readouterr().out


def test_hosted_failure_on_the_first_of_several_batches_does_not_duplicate_it():
    """Real bug: the local fallback for a batch that just failed on hosted
    rebuilt the remaining-spans list starting from that same batch's own
    start index instead of its end index, re-queuing a batch that had
    already been embedded (by the immediate local fallthrough) as if it
    were still pending. Confirmed: 10 texts, batch_size=5, hosted fails on
    the first batch -> 15 vectors returned for 10 input texts, with
    _embed_stale_by_hash's zip(stale_hashes, fresh_vectors) then silently
    misaligning every hash after the duplicate - a search index built from
    this run would return plausible-looking but wrong results for an
    unknown subset of chunks, with nothing in the logs to indicate it
    happened."""
    http = MagicMock()
    http.post.return_value = _hosted_response(402, {"detail": "requires a paid plan"})
    texts = [f"t{i}" for i in range(10)]
    local_calls = []

    def fake_local_embed(batch):
        local_calls.append(list(batch))
        return [[0.0] * 768] * len(batch)

    with patch("aletheore.search_index.get_api_key", return_value="tok"), \
         patch("aletheore.search_index.httpx.Client", return_value=http), \
         patch("aletheore.search_index.embed_texts", side_effect=fake_local_embed):
        vectors, _ = _embed_in_batches(texts, batch_size=5)

    assert len(vectors) == 10
    # Every input text embedded exactly once, not twice - flattening
    # local_calls (list of batches) must reproduce the original input with
    # no repeats.
    assert [t for batch in local_calls for t in batch] == texts


def test_hosted_failure_partway_through_raises_rather_than_mixing_providers():
    """Switching providers mid-run would put 1536-dimension vectors beside
    768-dimension ones in one index, which LanceDB rejects outright. A
    half-built index that errors is recoverable; one built from two models
    is not."""
    http = MagicMock()
    http.post.side_effect = [
        _hosted_response(200, {"vectors": [[0.1] * 1536]}),
        _hosted_response(502, {"detail": "provider down"}),
    ]

    with patch("aletheore.search_index.get_api_key", return_value="tok"), \
         patch("aletheore.search_index.httpx.Client", return_value=http), \
         patch("aletheore.search_index.embed_texts") as local, \
         pytest.raises(HostedEmbeddingUnavailableError):
        _embed_in_batches(["a", "b"], batch_size=1, already_consented=True)

    local.assert_not_called()


def test_no_token_means_no_hosted_call_at_all():
    http = MagicMock()
    with patch("aletheore.search_index.get_api_key", return_value=None), \
         patch("aletheore.search_index.httpx.Client", return_value=http), \
         patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.0]] * len(t)):
        _embed_in_batches(["chunk"])

    http.post.assert_not_called()


def test_allow_hosted_false_skips_hosted_call_even_with_a_token(capsys):
    http = MagicMock()
    with patch("aletheore.search_index.get_api_key", return_value="tok"), \
         patch("aletheore.search_index.httpx.Client", return_value=http), \
         patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.0] * 768] * len(t)):
        vectors, _ = _embed_in_batches(["chunk"], allow_hosted=False)

    http.post.assert_not_called()
    assert len(vectors[0]) == 768
    assert "not permitted in this context" in capsys.readouterr().err


def test_allow_hosted_true_alone_does_not_bypass_consent_outside_a_real_terminal(monkeypatch):
    # allow_hosted still defaults to True (preserving the CLI's wiring), but
    # that alone is no longer sufficient outside a real terminal - see
    # test_hosted_embedding_confirmation_fails_closed_outside_a_real_terminal_without_other_consent.
    # already_consented is the only way to get the old always-call-hosted
    # behavior without a tty.
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    http = MagicMock()
    http.post.return_value = _hosted_response(200, {"vectors": [[0.1] * 1536]})
    with patch("aletheore.search_index.get_api_key", return_value="tok"), \
         patch("aletheore.search_index.httpx.Client", return_value=http), \
         patch("aletheore.search_index.embed_texts") as local:
        vectors, _ = _embed_in_batches(["chunk"])  # no allow_hosted or already_consented kwarg

    http.post.assert_not_called()
    local.assert_called_once()

    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    with patch("aletheore.search_index.get_api_key", return_value="tok"), \
         patch("aletheore.search_index.httpx.Client", return_value=http):
        vectors, _ = _embed_in_batches(["chunk"], already_consented=True)

    http.post.assert_called_once()
    assert len(vectors[0]) == 1536


def test_file_header_comment_stops_at_the_first_definition():
    """Skipping past code to find a comment does not find the file header - it
    finds the first class or function docstring, and then staples that one
    symbol's description onto every other symbol in the file. Measured at
    Flask top-1 71.9% -> 65.6% before this stopped at definitions."""
    lines = [
        "import os",
        "",
        "class Session:",
        '    """Expands a basic dictionary with session attributes."""',
    ]
    assert _file_header_comment(lines) == ""


def test_file_header_comment_survives_a_multiline_import_block():
    """serde's `/// An efficient way of discarding data...` sits after a braced
    `use crate::de::{...}` block; treating the block's continuation lines as
    the end of the header lost exactly the sentence worth carrying."""
    lines = [
        "use crate::lib::*;",
        "",
        "use crate::de::{",
        "    Deserialize, Deserializer, Visitor,",
        "};",
        "",
        "/// An efficient way of discarding data from a deserializer.",
        "pub struct IgnoredAny;",
    ]
    assert "efficient way of discarding data" in _file_header_comment(lines)


def test_file_header_comment_extracts_a_multiline_python_module_docstring():
    # The standard PEP 257 module-docstring shape: body lines carry no
    # per-line comment marker of their own, so a purely marker-driven scan
    # silently dropped the whole thing and returned "" for the most common
    # Python file-header idiom there is.
    lines = [
        '"""',
        "Handles authentication for the app.",
        '"""',
        "",
        "import os",
    ]
    assert _file_header_comment(lines) == "Handles authentication for the app."


def test_file_header_comment_strips_both_quote_marks_from_a_single_line_docstring():
    # lstrip() only strips the LEFT side, so the closing """ used to leak
    # into the indexed text.
    lines = ['"""Session attributes."""', "", "import os"]
    context = _file_header_comment(lines)
    assert context == "Session attributes."
    assert '"""' not in context


def test_file_header_comment_drops_licence_boilerplate():
    """Every file in a repo carries the same licence header, so it adds no
    signal and dilutes the symbol it rides on."""
    lines = [
        "// Copyright 2013 Julien Schmidt. All rights reserved.",
        "// Use of this source code is governed by a BSD-style licence.",
        "",
        "// Param is a single URL parameter.",
        "type Param struct {",
    ]
    context = _file_header_comment(lines)
    assert "Copyright" not in context
    assert "Param is a single URL parameter" in context


def test_file_header_comment_drops_a_project_banner_line():
    """"Slim Framework (https://slimframework.com)" carries no licence
    keyword at all, so it survived the old filter untouched - the single
    most common leaked string measured on slimphp/Slim (121 of 455
    chunks)."""
    lines = [
        "/**",
        " * Slim Framework (https://slimframework.com)",
        " *",
        " * @license https://github.com/slimphp/Slim/blob/4.x/LICENSE.md (MIT License)",
        " */",
        "",
        "class App {",
    ]
    context = _file_header_comment(lines)
    assert "Slim Framework" not in context
    assert "@license" not in context


def test_file_header_comment_drops_a_bare_doc_tag_and_its_trailing_comment_terminator():
    """The real banner closes with "@api */" on one line - @api carries no
    legal keyword, and the closing "*/" trails whatever's left after the
    tag itself is filtered, or would leak in on its own if it weren't."""
    lines = [
        "/**",
        " * Slim Framework (https://slimframework.com)",
        " *",
        " * @api */",
        "",
        "class App {",
    ]
    context = _file_header_comment(lines)
    assert "@api" not in context
    assert "*/" not in context


def test_file_header_comment_strips_a_trailing_comment_terminator_from_real_content():
    """A legitimate doc line closing the block on the same line
    ("real content */") must still lose the terminator, independent of
    whether the line is otherwise noise."""
    lines = ["/**", " * Handles authentication for the app. */", "", "class Auth {"]
    context = _file_header_comment(lines)
    assert context == "Handles authentication for the app."


def test_is_auxiliary_path_flags_documentation_and_benchmark_directories():
    """Measured: zod spent 28% of its top-5 slots on packages/docs and
    packages/bench, gson 21% on proto, metrics and extras."""
    assert _is_auxiliary_path("packages/docs/app/page.tsx")
    assert _is_auxiliary_path("packages/bench/instanceof.ts")
    assert _is_auxiliary_path("metrics/src/main/java/Benchmark.java")
    assert _is_auxiliary_path("examples/basic/main.go")


def test_is_auxiliary_path_does_not_flag_ordinary_library_code():
    assert not _is_auxiliary_path("packages/zod/src/v4/core/parse.ts")
    assert not _is_auxiliary_path("src/flask/sessions.py")
    # The marker has to be a directory, not part of a file's name.
    assert not _is_auxiliary_path("src/aletheore/benchmarks.py")


def test_is_barrel_file_flags_a_high_fanout_thin_file():
    """colinhacks/zod's packages/*/src/index.ts shape: a short file that is
    almost entirely re-export statements."""
    assert _is_barrel_file(imports=[f"mod{i}" for i in range(20)], line_count=40)


def test_is_barrel_file_does_not_flag_a_large_implementation_with_many_imports():
    """High absolute import count alone isn't enough - a real, large module
    can legitimately import 20+ collaborators across hundreds of lines."""
    assert not _is_barrel_file(imports=[f"mod{i}" for i in range(20)], line_count=800)


def test_is_barrel_file_does_not_flag_a_small_file_with_few_imports():
    """High ratio alone isn't enough either - a small real file with a
    couple of imports shouldn't trip the absolute-count floor."""
    assert not _is_barrel_file(imports=["a", "b"], line_count=5)


def test_rrf_fuse_demotes_a_barrel_hit_below_an_implementation():
    def chunk(path, is_barrel):
        return {
            "module_path": path,
            "symbol_name": "parse",
            "start_line": 1,
            "is_barrel_file": is_barrel,
        }

    barrel_hit = chunk("packages/resolution/src/index.ts", True)
    library_hit = chunk("packages/zod/src/v4/core/parse.ts", False)

    fused = _rrf_fuse([barrel_hit, library_hit], [barrel_hit, library_hit])

    assert fused[0]["module_path"] == "packages/zod/src/v4/core/parse.ts"


def test_rrf_fuse_still_surfaces_a_barrel_hit_when_nothing_else_matches():
    """A demotion, not an exclusion - matches _is_auxiliary_path's own
    reasoning below."""
    only_hit = {
        "module_path": "packages/resolution/src/index.ts",
        "symbol_name": None,
        "start_line": 1,
        "is_barrel_file": True,
    }

    fused = _rrf_fuse([only_hit], [only_hit])

    assert len(fused) == 1


def test_rrf_fuse_demotes_an_auxiliary_hit_below_library_code():
    def chunk(path):
        return {"module_path": path, "symbol_name": "parse", "start_line": 1}

    docs_hit = chunk("packages/docs/app/page.tsx")
    library_hit = chunk("packages/zod/src/v4/core/parse.ts")

    fused = _rrf_fuse([docs_hit, library_hit], [docs_hit, library_hit])

    assert fused[0]["module_path"] == "packages/zod/src/v4/core/parse.ts"


def test_rrf_fuse_still_surfaces_an_auxiliary_hit_when_nothing_else_matches():
    """A demotion, not an exclusion - an examples/ directory is sometimes the
    only place a feature is demonstrated."""
    only_hit = {"module_path": "examples/basic/main.go", "symbol_name": "main", "start_line": 1}

    fused = _rrf_fuse([only_hit], [only_hit])

    assert len(fused) == 1


def test_is_test_path_excludes_dotnet_test_project_conventions():
    """.NET names test projects after the assembly they cover, none of which
    is an exact match for "tests". Measured on AutoMapper/AutoMapper: all 15
    questions returned src/UnitTests/ files ahead of the implementation, for
    0.0% top-1."""
    assert _is_test_path("src/UnitTests/ForAllMembers.cs")
    assert _is_test_path("src/AutoMapper.DI.Tests/Profiles.cs")
    assert _is_test_path("src/IntegrationTests/Foo.java")


def test_is_test_path_does_not_swallow_ordinary_words_ending_in_test():
    """Matched on the plural only - "latest" ends with "test"."""
    assert not _is_test_path("lib/latest/thing.js")
    assert not _is_test_path("src/greatest.py")
    assert not _is_test_path("src/AutoMapper/Mapper.cs")


def test_is_test_path_does_not_exclude_ordinary_words_ending_in_tests():
    # Batch 5 finding 5: the .NET-suffix fix's endswith("tests") ran against
    # already-lowercased path segments, so it couldn't tell "UnitTests" (a
    # real .NET test-project name, signalled by the Unit->Tests case
    # transition) apart from an ordinary word that merely ends in the same
    # five letters - "Contests", "Protests", "Attests" - which have no such
    # boundary. This was a hard exclusion (file dropped from the index
    # entirely), not a rank penalty.
    assert not _is_test_path("src/Contests/ContestController.cs")
    assert not _is_test_path("src/Protests/ProtestTracker.java")
    assert not _is_test_path("src/Attests/Foo.cs")
    # The real .NET conventions this fix exists for must still be excluded.
    assert _is_test_path("src/UnitTests/ForAllMembers.cs")
    assert _is_test_path("src/AutoMapper.DI.Tests/Profiles.cs")
    assert _is_test_path("src/IntegrationTests/Foo.java")


def test_is_test_path_excludes_colocated_test_suffix_beyond_jvm():
    # Real gap found while extending this same convention to file-page
    # ranking (wiki_mapping.is_demoted_path): the co-located suffix check
    # was scoped to kt/kts/java only, so PHP (PHPUnit) and Swift (XCTest)
    # test files using the identical "ClassNameTest(s).<ext>" convention -
    # confirmed empirically, not assumed - were never excluded, the same
    # false-negative class the JVM fix above exists for.
    assert _is_test_path("src/Foo/BarTest.php")
    assert _is_test_path("src/Foo/BarTests.swift")
    assert _is_test_path("src/Foo/BarTest.scala")
    # Ordinary words merely ending in "Test(s)" must still survive, same
    # false-positive class the JVM fix already guards against.
    assert not _is_test_path("src/Foo/Contest.php")
    assert not _is_test_path("src/Foo/Attestation.swift")


def test_is_test_path_excludes_jvm_colocated_test_suffix():
    # Real bug found via audit: dead_code.py already excludes this exact
    # shape (its own TEST_PATH_PATTERNS, citing android/architecture-
    # samples) but the fix was never carried over to this module's own,
    # independently-implemented test-path check. _has_dotnet_test_suffix
    # can't catch it: it requires "Tests?" at the literal end of the path
    # segment, but a real filename ends in ".kt"/".java", not "Test" - so
    # a co-located test file (FooTest.kt beside Foo.kt, the ordinary
    # layout for a JVM package with no dedicated test source set) was
    # never excluded, polluting search results with test code.
    assert _is_test_path("app/src/main/java/com/example/todoapp/data/DefaultTaskRepositoryTest.kt")
    assert _is_test_path("src/main/java/com/example/FooTest.kt")
    assert _is_test_path("app/src/test/java/com/example/BarTest.java")
    # An ordinary word that merely ends in "test" ("Contest", "Attestation")
    # must not be swallowed - same false-positive class the .NET fix above
    # already guards against, for the JVM shape.
    assert not _is_test_path("src/main/java/com/example/Contest.kt")
    assert not _is_test_path("src/main/java/com/example/Attestation.java")
    assert not _is_test_path("app/src/main/java/com/example/todoapp/data/DefaultTaskRepository.kt")


def test_detect_query_language_reads_an_explicit_language_mention():
    """apache/thrift implements TBinaryProtocol in seven languages, so a question
    naming one has a single correct answer and six near-identical wrong ones."""
    assert _detect_query_language("Where is TBinaryProtocol in the C++ library?") == "cpp"
    assert _detect_query_language("Where is TCompactProtocol in the Ruby library?") == "ruby"
    assert _detect_query_language("Where is the binary protocol in the Go library?") == "go"
    assert _detect_query_language("Where is TProtocol defined in the Java library?") == "java"
    assert _detect_query_language("Where is the JavaScript entry point?") == "javascript"


def test_detect_query_language_ignores_ordinary_english():
    """A wrong pre-filter is worse than none - it removes the correct answer from
    the candidate pool rather than merely ranking it lower. "go" is a verb far
    more often than a language."""
    assert _detect_query_language("Where do requests go before reaching the handler?") is None
    assert _detect_query_language("Where does the router go to match a path?") is None
    assert _detect_query_language("How is a session turned into a signed cookie?") is None


def test_detect_query_language_declines_when_two_languages_are_named():
    """Not a scoping request; filtering to either would be a guess."""
    assert _detect_query_language("Where is the C++ and Java code compared?") is None


def test_detect_query_language_does_not_confuse_java_with_javascript():
    assert _detect_query_language("Where is the JavaScript adapter?") == "javascript"


def test_detect_query_language_reads_the_plain_in_cpp_and_in_csharp_phrasing():
    # Batch 5 finding 6: \bin\s+c\b (meant to catch a bare "C" reference)
    # also matched inside "in C++"/"in C#", since \b is satisfied by any
    # non-word character - "+" and "#" both qualify. That collided with the
    # already-correct unambiguous cpp/csharp match, populating `found` with
    # two entries ({"cpp", "c"} / {"csharp", "c"}) and tripping the
    # two-languages-named decline guard - on the exact plain phrasing
    # ("...implemented in C++?") this feature was built to handle, not a
    # contrived edge case.
    assert _detect_query_language("Where is this implemented in C#") == "csharp"
    assert _detect_query_language("Where is TBinaryProtocol implemented in C++") == "cpp"
    # The bare-"C" cued match this pattern exists for must still work.
    assert _detect_query_language("Where is this implemented in C") == "c"


_HOSTED_BATCH_TEST_UNIT = (
    "def handle_request(request, context):\n"
    "    if not context.authenticated:\n"
    "        raise PermissionError('missing credentials')\n"
    "    payload = deserialize(request.body)\n"
    "    result = process(payload, context.user_id)\n"
    "    return serialize(result)\n\n"
)


def _real_token_count(text: str) -> int:
    """Ground truth via the actual bundled tokenizer, not an assumed ratio."""
    return len(search_index_module._hosted_tokenizer().encode(text).ids)


def _repeat_below_token_target(unit: str, target_tokens: int) -> str:
    """Repeat `unit` as many whole times as fit under target_tokens.

    Floors rather than rounds so the result's real token count never exceeds
    target_tokens - callers rely on that to reason about sums of copies.
    """
    unit_tokens = _real_token_count(unit)
    reps = max(1, target_tokens // unit_tokens)
    return unit * reps


def test_hosted_batches_bound_a_request_by_tokens_not_just_count():
    """The hosted embedder's real cost is per token; EMBED_BATCH_SIZE was
    tuned against Ollama, where it costs per request. A char-count proxy for
    tokens went through eight recalibrations chasing a chars-per-token ratio
    that varies 2.564-4.08 across real corpora (see search_index.py's
    HOSTED_EMBED_MAX_TOKENS comment) - real token counts replace the guess.

    Four chunks each sized (by real tokenizer measurement, not a character
    literal) to just under half HOSTED_EMBED_MAX_TOKENS, so pairs fit a
    request but a third would not - well under the EMBED_BATCH_SIZE count
    cap, so the token bound is what forces the split into two spans of two.
    """
    half_cap = search_index_module.HOSTED_EMBED_MAX_TOKENS // 2
    half_text = _repeat_below_token_target(_HOSTED_BATCH_TEST_UNIT, half_cap)
    half_tokens = _real_token_count(half_text)
    # Preconditions the split below relies on - fail loudly here rather than
    # silently passing on a wrong assumption if tokenizer behavior changes.
    assert 2 * half_tokens <= search_index_module.HOSTED_EMBED_MAX_TOKENS
    assert 3 * half_tokens > search_index_module.HOSTED_EMBED_MAX_TOKENS

    texts = [half_text] * 4
    spans = search_index_module._hosted_batches(texts, search_index_module.EMBED_BATCH_SIZE)

    assert len(spans) == 2, "tokens over the cap must not go out as one request"
    for start, end in spans:
        span_tokens = sum(_real_token_count(t) for t in texts[start:end])
        assert span_tokens <= search_index_module.HOSTED_EMBED_MAX_TOKENS


def test_hosted_batches_still_respect_the_count_cap_for_small_texts():
    """Token-bounding is additional, not a replacement: many tiny chunks are
    cheap per token but still one request's worth of overhead each."""
    texts = ["def f(): pass\n"] * 300
    spans = search_index_module._hosted_batches(texts, search_index_module.EMBED_BATCH_SIZE)

    assert [end - start for start, end in spans] == [200, 100]


def test_hosted_batches_never_drop_a_text_larger_than_the_token_cap():
    """Chunks are truncated upstream, so this only fires on a pathological
    input - and embedding it slowly beats not embedding it at all, which is
    what silently skipping it would mean for that file's searchability."""
    oversized = _repeat_below_token_target(
        _HOSTED_BATCH_TEST_UNIT, search_index_module.HOSTED_EMBED_MAX_TOKENS * 3
    )
    # _repeat_below_token_target floors to stay *under* its target, so bump
    # it past the real cap explicitly rather than trusting the 3x headroom.
    oversized *= 2
    assert _real_token_count(oversized) > search_index_module.HOSTED_EMBED_MAX_TOKENS
    texts = ["small", oversized, "small"]
    spans = search_index_module._hosted_batches(texts, search_index_module.EMBED_BATCH_SIZE)

    covered = [i for start, end in spans for i in range(start, end)]
    assert covered == [0, 1, 2], "every text must appear in exactly one span"
    assert (1, 2) in spans, "the oversized text goes out on its own"


def test_provider_switch_mid_rebuild_does_not_embed_stale_chunks_twice(tmp_path):
    def evidence(body):
        (tmp_path / "a.py").write_text(f"def f():\n    return {body}\n")
        (tmp_path / "b.py").write_text("def g():\n    return 2\n")
        return {"repository": {"modules": [
            {"path": p, "language": "python", "imports": [],
             "symbols": {"functions": [{"name": p[0], "start_line": 1, "end_line": 2}], "classes": []}}
            for p in ("a.py", "b.py")]}}

    with patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.1] * 768] * len(t)):
        build_index(tmp_path, evidence(1))

    embedded = []

    def new_provider(texts):
        embedded.extend(texts)
        return [[0.2] * 1536] * len(texts)

    with patch("aletheore.search_index.embed_texts", side_effect=new_provider):
        build_index(tmp_path, evidence(99))

    # a.py changed (stale) and b.py was reusable but invalidated by the switch:
    # each chunk should be embedded exactly once, never the stale one twice.
    assert len(embedded) == len(set(embedded))
    assert len(embedded) == 2


def test_provider_switch_with_zero_stale_chunks_does_not_embed_chunks_0_twice(tmp_path):
    """Sibling of the test above, and the scenario this function's own
    comments call the canonical motivating case: "lost the provider, nothing
    edited" - zero stale chunks (every hash still matches the previous
    index) but the provider switched underneath the rebuild.

    Reproduced before the fix: with no stale chunks, `fresh` stayed empty, so
    the one-item probe embed that discovers the new dimension (chunks[0]'s
    text) was thrown away instead of reused - the subsequent `elif missing:`
    full re-embed paid to embed chunks[0] a second time."""
    def evidence():
        (tmp_path / "a.py").write_text("def f():\n    return 1\n")
        (tmp_path / "b.py").write_text("def g():\n    return 2\n")
        return {"repository": {"modules": [
            {"path": p, "language": "python", "imports": [],
             "symbols": {"functions": [{"name": p[0], "start_line": 1, "end_line": 2}], "classes": []}}
            for p in ("a.py", "b.py")]}}

    with patch("aletheore.search_index.embed_texts", side_effect=lambda t: [[0.1] * 768] * len(t)):
        build_index(tmp_path, evidence())

    embedded = []

    def new_provider(texts):
        embedded.extend(texts)
        return [[0.2] * 1536] * len(texts)

    # Same content as the first build - nothing edited, every chunk hash
    # already matches the existing index - but the provider switched.
    with patch("aletheore.search_index.embed_texts", side_effect=new_provider):
        build_index(tmp_path, evidence())

    assert len(embedded) == len(set(embedded))
    assert len(embedded) == 2


def test_hosted_embedding_says_once_per_run_that_it_uploads_source_chunks(monkeypatch, capsys):
    # Audit finding 10/12: a saved Aletheore token silently switches indexing to
    # the hosted embedder, the one CLI path that uploads source code, and a token
    # set through ALETHEORE_API_TOKEN never passes a prompt that could say so.
    import aletheore.search_index as search_index_module
    from aletheore.credentials import HOSTED_EMBEDDINGS_DISCLOSURE

    monkeypatch.setenv("ALETHEORE_API_TOKEN", "tok")
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    monkeypatch.setattr(
        search_index_module, "embed_texts_hosted", lambda batch, token, repo_id=None: [[0.0] * 768 for _ in batch]
    )

    search_index_module._embed_in_batches(["def a(): pass", "def b(): pass"], already_consented=True)
    search_index_module._embed_in_batches(["def c(): pass", "def d(): pass"], already_consented=True)
    captured = capsys.readouterr()

    assert captured.err.count(HOSTED_EMBEDDINGS_DISCLOSURE) == 1
    assert HOSTED_EMBEDDINGS_DISCLOSURE not in captured.out


def test_a_single_hosted_query_embedding_does_not_print_the_upload_notice(monkeypatch, capsys):
    import aletheore.search_index as search_index_module

    monkeypatch.setenv("ALETHEORE_API_TOKEN", "tok")
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    monkeypatch.setattr(
        search_index_module, "embed_texts_hosted", lambda batch, token, repo_id=None: [[0.0] * 768 for _ in batch]
    )

    search_index_module._embed_in_batches(["how is auth handled?"], is_query=True)

    assert capsys.readouterr().err == ""


def test_one_hosted_code_chunk_still_gets_the_upload_notice(monkeypatch, capsys):
    # The notice used to depend on the batch holding more than one text, so a one-chunk repo, or
    # the single changed chunk of a watch-mode re-index, uploaded source code with no notice.
    import aletheore.search_index as search_index_module
    from aletheore.credentials import HOSTED_EMBEDDINGS_DISCLOSURE

    monkeypatch.setenv("ALETHEORE_API_TOKEN", "tok")
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    monkeypatch.setattr(
        search_index_module, "embed_texts_hosted", lambda batch, token, repo_id=None: [[0.0] * 768 for _ in batch]
    )

    search_index_module._embed_in_batches(["def only_chunk(): pass"], already_consented=True)

    assert HOSTED_EMBEDDINGS_DISCLOSURE in capsys.readouterr().err


def test_searching_a_hosted_index_does_not_print_the_upload_notice(monkeypatch, tmp_path, capsys):
    # A search embeds the question, not the repository, so it must stay silent even though it uses
    # the same hosted embedder: the notice is decided by is_query, not by how many texts there are.
    import lancedb

    import aletheore.search_index as search_index_module
    from aletheore.search_index import TABLE_NAME, _index_path

    index_path = _index_path(tmp_path)
    index_path.parent.mkdir(parents=True)
    lancedb.connect(str(index_path)).create_table(
        TABLE_NAME,
        data=[{
            "module_path": "a.py", "symbol_name": "foo", "start_line": 1, "end_line": 2,
            "language": "python", "imports": [], "text": "def foo(): pass",
            "chunk_hash": "abc", "vector": [0.1] * 768,
        }],
    )
    monkeypatch.setenv("ALETHEORE_API_TOKEN", "tok")
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    monkeypatch.setattr(
        search_index_module, "embed_texts_hosted", lambda batch, token, repo_id=None: [[0.2] * 768 for _ in batch]
    )

    search_index_module.search_index(tmp_path, "where is foo")

    assert capsys.readouterr().err == ""


def test_hosted_embedding_on_a_real_terminal_blocks_for_confirmation(monkeypatch):
    # Real gap Strix flagged but declined to file as a finding (a policy
    # question, not a clear bug): a saved ALETHEORE_API_TOKEN silently
    # switched 'aletheore index' to uploading source code, with only a
    # passive one-time notice and no way to say no - unlike the
    # OpenAI-fallback gate's real [y/N] prompt just above in this file.
    monkeypatch.setenv("ALETHEORE_API_TOKEN", "tok")
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    monkeypatch.setattr(sys, "stdin", MagicMock(isatty=lambda: True))
    confirm_fn = MagicMock(return_value=True)
    hosted = MagicMock(return_value=[[0.0] * 768])

    with patch("aletheore.search_index.embed_texts_hosted", hosted):
        search_index_module._embed_in_batches(["def a(): pass"], confirm_fn=confirm_fn)

    confirm_fn.assert_called_once()
    hosted.assert_called_once()


def test_declining_the_hosted_embedding_confirmation_falls_back_to_local(monkeypatch):
    monkeypatch.setenv("ALETHEORE_API_TOKEN", "tok")
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    monkeypatch.setattr(sys, "stdin", MagicMock(isatty=lambda: True))
    confirm_fn = MagicMock(return_value=False)
    hosted = MagicMock(return_value=[[0.0] * 768])
    local = MagicMock(return_value=[[0.1] * 768])

    with patch("aletheore.search_index.embed_texts_hosted", hosted), \
         patch("aletheore.search_index.embed_texts", local):
        search_index_module._embed_in_batches(["def a(): pass"], confirm_fn=confirm_fn)

    hosted.assert_not_called()
    local.assert_called_once()


def test_hosted_embedding_confirmation_is_asked_at_most_once_per_process(monkeypatch):
    # Must hold for every later batch of the same index build (or every
    # later rebuild of a long-running `aletheore watch` loop), not
    # re-prompt each time.
    monkeypatch.setenv("ALETHEORE_API_TOKEN", "tok")
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    monkeypatch.setattr(sys, "stdin", MagicMock(isatty=lambda: True))
    confirm_fn = MagicMock(return_value=True)
    hosted = MagicMock(return_value=[[0.0] * 768])

    with patch("aletheore.search_index.embed_texts_hosted", hosted):
        search_index_module._embed_in_batches(["def a(): pass"], confirm_fn=confirm_fn)
        search_index_module._embed_in_batches(["def b(): pass"], confirm_fn=confirm_fn)

    confirm_fn.assert_called_once()


def test_hosted_embedding_confirmation_fails_closed_outside_a_real_terminal_without_other_consent(monkeypatch):
    # Flash Review catch: a non-tty stdin used to be treated as proof the
    # caller's `allow_hosted` reflected consent from elsewhere (MCP, a CI
    # job), but the plain CLI path (`aletheore index`) defaults
    # `allow_hosted` to True with no other consent channel at all - a human
    # running it with piped/redirected stdin got silently auto-approved
    # with no real opportunity to decline. With no `already_consented`
    # signal, a non-tty caller must now fail closed (decline, fall back to
    # the local provider) rather than auto-upload.
    monkeypatch.setenv("ALETHEORE_API_TOKEN", "tok")
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    monkeypatch.setattr(sys, "stdin", MagicMock(isatty=lambda: False))
    confirm_fn = MagicMock(return_value=False)
    hosted = MagicMock(return_value=[[0.0] * 768])
    local = MagicMock(return_value=[[0.1] * 768])

    with patch("aletheore.search_index.embed_texts_hosted", hosted), \
         patch("aletheore.search_index.embed_texts", local):
        search_index_module._embed_in_batches(["def a(): pass"], confirm_fn=confirm_fn)

    confirm_fn.assert_not_called()
    hosted.assert_not_called()
    local.assert_called_once()


def test_hosted_embedding_confirmation_is_skipped_when_already_consented(monkeypatch):
    # MCP's own aletheore_index tool call: it is always non-interactive
    # (stdio protocol, nobody to answer a prompt) but has already obtained
    # real consent through its own EFFECT_EXTERNAL permission grant, so it
    # passes already_consented=True instead of relying on tty detection.
    monkeypatch.setenv("ALETHEORE_API_TOKEN", "tok")
    monkeypatch.setattr(search_index_module, "_hosted_embedding_confirmed", None)
    monkeypatch.setattr(sys, "stdin", MagicMock(isatty=lambda: False))
    confirm_fn = MagicMock(return_value=False)
    hosted = MagicMock(return_value=[[0.0] * 768])

    with patch("aletheore.search_index.embed_texts_hosted", hosted):
        search_index_module._embed_in_batches(
            ["def a(): pass"], confirm_fn=confirm_fn, already_consented=True
        )

    confirm_fn.assert_not_called()
    hosted.assert_called_once()


def _write_vector_table(index_path, count, dim):
    import lancedb
    import numpy as np
    import pyarrow as pa

    rng = np.random.default_rng(3)
    vectors = rng.standard_normal((count, dim)).astype("float32")
    table = pa.table(
        {
            "chunk_hash": [f"h{i}" for i in range(count)],
            "embedder": ["m"] * count,
            "vector": pa.FixedSizeListArray.from_arrays(pa.array(vectors.ravel()), dim),
        }
    )
    lancedb.connect(str(index_path)).create_table("chunks", data=table, mode="overwrite")
    return vectors


def test_reusable_vectors_returns_the_stored_vectors_keyed_by_chunk_hash(tmp_path):
    import numpy as np

    stored = _write_vector_table(tmp_path / "idx", count=50, dim=16)
    vectors, embedder = _reusable_vectors(tmp_path / "idx")
    assert embedder == "m" and len(vectors) == 50
    assert all(len(v) == 16 for v in vectors.values())
    np.testing.assert_allclose(np.asarray(vectors["h7"]), stored[7], rtol=1e-6)


def test_reusable_vectors_keeps_memory_near_the_size_of_the_vectors_themselves(tmp_path):
    # Python lists of floats cost about 8x the float32 data (1 GB per 40,000 chunks of 768 dimensions, so about 4 GB
    # for Apache Camel on every re-index just to reuse unchanged vectors).
    import tracemalloc

    _write_vector_table(tmp_path / "idx", count=4000, dim=64)
    tracemalloc.start()
    vectors, _ = _reusable_vectors(tmp_path / "idx")
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert len(vectors) == 4000
    raw_bytes = 4000 * 64 * 4
    assert peak < raw_bytes * 3, f"peak {peak} bytes for {raw_bytes} bytes of vectors"


def test_detect_query_language_requires_word_boundaries():
    from aletheore.search_index import _detect_query_language

    assert _detect_query_language("how is trust verified for untrusted inputs?") is None
    assert _detect_query_language("how does the .network layer handle retries?") is None
    assert _detect_query_language("where is this implemented in Rust?") == "rust"
    assert _detect_query_language("where is this implemented in C++?") == "cpp"
    assert _detect_query_language("where is this implemented in C#?") == "csharp"
    assert _detect_query_language("where is this implemented in .NET?") == "csharp"


@pytest.mark.parametrize("question,language", [
    ("how does the ASP.NET controller route?", "csharp"),
    ("where is the vb.net port?", "csharp"),
    ("does this run on python3?", "python"),
    ("which c++17 features are used?", "cpp"),
])
def test_detect_query_language_keeps_versioned_and_dotted_names(question, language):
    from aletheore.search_index import _detect_query_language

    assert _detect_query_language(question) == language
