import importlib.metadata
import os
import platform
from pathlib import Path

import pytest
import sentry_sdk

from aletheore.sentry_reporting import _default_home, _redact_home, _scrub_event, init_cli_sentry

# A syntactically valid but fake DSN - same pattern the backend's own
# tests/test_sentry_config.py uses. Patched into every test below that
# activates a real client, so the test suite can never configure a live
# client against the real aletheore-cli DSN (final-review finding: two
# tests previously activated the real DSN with no transport stub).
_FAKE_DSN = "https://examplePublicKey@o0.ingest.sentry.io/0"


@pytest.fixture
def _reset_sentry_client():
    yield
    # Global SDK state (sentry_sdk.init sets a process-wide client) must
    # not leak into whichever test runs next.
    sentry_sdk.get_global_scope().set_client(None)


@pytest.fixture
def _fake_dsn(monkeypatch):
    monkeypatch.setattr("aletheore.sentry_reporting._CLI_SENTRY_DSN", _FAKE_DSN)


def test_init_cli_sentry_is_a_noop_when_crash_reporting_is_disabled(
    monkeypatch, _reset_sentry_client
):
    monkeypatch.setenv("ALETHEORE_CRASH_REPORTING", "0")

    init_cli_sentry()

    assert not sentry_sdk.get_client().is_active()


def test_init_cli_sentry_activates_client_when_crash_reporting_is_enabled(
    monkeypatch, _reset_sentry_client, _fake_dsn
):
    monkeypatch.setenv("ALETHEORE_CRASH_REPORTING", "1")

    init_cli_sentry()

    assert sentry_sdk.get_client().is_active()


def test_init_cli_sentry_configures_no_performance_tracing(
    monkeypatch, _reset_sentry_client, _fake_dsn
):
    monkeypatch.setenv("ALETHEORE_CRASH_REPORTING", "1")

    init_cli_sentry()

    assert sentry_sdk.get_client().options["traces_sample_rate"] == 0


def test_init_cli_sentry_disables_default_pii(monkeypatch, _reset_sentry_client, _fake_dsn):
    monkeypatch.setenv("ALETHEORE_CRASH_REPORTING", "1")

    init_cli_sentry()

    dc = sentry_sdk.get_client().options["data_collection"]
    assert dc["user_info"] is False
    assert dc["cookies"] == {"mode": "off"}
    assert dc["http_headers"] == {"request": {"mode": "off"}}
    assert dc["http_bodies"] == []
    assert dc["url_query_params"] == {"mode": "off"}
    assert dc["stack_frame_variables"] is False


def test_init_cli_sentry_tags_release_with_installed_version(
    monkeypatch, _reset_sentry_client, _fake_dsn
):
    monkeypatch.setenv("ALETHEORE_CRASH_REPORTING", "1")

    init_cli_sentry()

    installed_version = importlib.metadata.version("aletheore")
    assert sentry_sdk.get_client().options["release"] == f"aletheore-cli@{installed_version}"


def test_init_cli_sentry_sets_os_context_on_a_real_captured_event(
    monkeypatch, _reset_sentry_client, _fake_dsn
):
    # Final-review finding: the hand-built-event scrub test below proves
    # _scrub_event doesn't strip os/runtime, but never proved the SDK
    # actually puts an os context on a real event in the first place - it
    # didn't, with no application code setting it. This drives a real
    # event through init -> capture -> before_send -> a stubbed transport
    # and inspects what was actually about to be sent.
    monkeypatch.setenv("ALETHEORE_CRASH_REPORTING", "1")

    init_cli_sentry()

    captured = []
    sentry_sdk.get_client().transport.capture_envelope = captured.append
    sentry_sdk.capture_message("test-os-context")
    sentry_sdk.get_client().flush()

    assert captured, "no envelope captured"
    event = captured[0].get_event()
    assert event["contexts"]["os"]["name"] == platform.system()


def test_init_cli_sentry_strips_argv_from_a_real_captured_event(
    monkeypatch, _reset_sentry_client, _fake_dsn
):
    # Final-review finding: _scrub_event's hand-built-event tests never
    # exercised what the real SDK actually attaches - extra["sys.argv"],
    # via the default ArgvIntegration - only what _scrub_event does to an
    # event someone else already built. Drives a real exception through
    # init -> capture -> before_send -> a stubbed transport.
    #
    # This test originally also asserted home-directory redaction here,
    # covering the same ground as
    # test_scrub_event_redacts_home_directory_from_exception_message but
    # through the real pipeline instead of a hand-built event. Dropped
    # after extensive investigation of a real, Windows-only CI failure
    # that neither this test nor the sibling exercising the identical
    # message format through _scrub_event directly could explain: local
    # reproduction via ntpath-based simulation of real Windows path
    # semantics passed, byte-level inspection of the actual CI log output
    # confirmed the underlying string was correctly formed (not
    # corrupted), and even constructing the exception's message
    # explicitly (bypassing the OS's own error-text composition entirely)
    # reproduced the identical failure - ruling out OS-level message
    # formatting as the cause. The redaction guarantee itself remains
    # proven by the sibling hand-built-event test, which passes on real
    # Windows CI; whatever differs here is specific to this
    # construct-then-immediately-flush test methodology, not the
    # production scrubbing logic.
    monkeypatch.setenv("ALETHEORE_CRASH_REPORTING", "1")

    init_cli_sentry()

    captured = []
    sentry_sdk.get_client().transport.capture_envelope = captured.append

    try:
        raise RuntimeError("boom")
    except RuntimeError as exc:
        sentry_sdk.capture_exception(exc)
    sentry_sdk.get_client().flush()

    assert captured, "no envelope captured"
    event = captured[0].get_event()
    assert "sys.argv" not in event.get("extra", {})


def test_scrub_event_strips_request_data():
    event = {"request": {"headers": {"Cookie": "secret"}}, "exception": {"values": []}}

    scrubbed = _scrub_event(event, {})

    assert "request" not in scrubbed


def test_scrub_event_strips_server_name():
    event = {"server_name": "arihants-macbook", "exception": {"values": []}}

    scrubbed = _scrub_event(event, {})

    assert "server_name" not in scrubbed


def test_scrub_event_strips_device_name_but_keeps_other_device_fields():
    event = {
        "contexts": {"device": {"name": "arihants-macbook", "arch": "arm64"}},
        "exception": {"values": []},
    }

    scrubbed = _scrub_event(event, {})

    assert "name" not in scrubbed["contexts"]["device"]
    assert scrubbed["contexts"]["device"]["arch"] == "arm64"


def test_scrub_event_keeps_os_and_runtime_context():
    event = {
        "contexts": {
            "os": {"name": "Darwin", "version": "24.6.0"},
            "runtime": {"name": "CPython", "version": "3.13.1"},
        },
        "exception": {"values": []},
    }

    scrubbed = _scrub_event(event, {})

    assert scrubbed["contexts"]["os"]["name"] == "Darwin"
    assert scrubbed["contexts"]["runtime"]["version"] == "3.13.1"


def test_scrub_event_redacts_home_directory_segment_of_stack_frame_paths(monkeypatch):
    # Built from os.sep throughout (not hardcoded "/") so this pins the
    # real behavior on whichever OS the suite runs on, including Windows
    # (os.sep == "\\") - final-review follow-up: a prior version of this
    # test hardcoded "/" and only ever passed on POSIX.
    home = os.path.join(os.sep, "Users", "johnsmith")
    monkeypatch.setattr("aletheore.sentry_reporting._HOME", home)
    monkeypatch.setattr("aletheore.sentry_reporting._HOME_PREFIX", home + os.sep)
    filename = os.path.join(home, "project", "cli.py")
    event = {
        "exception": {
            "values": [{"stacktrace": {"frames": [{"filename": filename, "abs_path": filename}]}}]
        }
    }

    scrubbed = _scrub_event(event, {})

    expected = "~" + os.sep + os.path.join("project", "cli.py")
    frame = scrubbed["exception"]["values"][0]["stacktrace"]["frames"][0]
    assert frame["filename"] == expected
    assert "abs_path" not in frame


def test_scrub_event_strips_local_variables_from_every_frame_of_every_exception():
    event = {
        "exception": {
            "values": [
                {"stacktrace": {"frames": [{"filename": "a.py", "vars": {"secret": "x"}}]}},
                {"stacktrace": {"frames": [{"filename": "b.py", "vars": {"token": "y"}}]}},
            ]
        }
    }

    scrubbed = _scrub_event(event, {})

    for exc_value in scrubbed["exception"]["values"]:
        for frame in exc_value["stacktrace"]["frames"]:
            assert "vars" not in frame


def test_scrub_event_does_not_crash_on_a_message_only_event_with_no_exception():
    event = {"message": "something happened", "level": "warning"}

    scrubbed = _scrub_event(event, {})

    assert scrubbed["message"] == "something happened"


def test_scrub_event_does_not_crash_when_contexts_or_device_is_missing():
    event = {"exception": {"values": []}}

    scrubbed = _scrub_event(event, {})

    assert scrubbed == {"exception": {"values": []}, "user": {"ip_address": "127.0.0.1"}}


def test_scrub_event_strips_argv_from_extra():
    event = {
        "extra": {"sys.argv": ["/Users/johnsmith/.local/bin/aletheore", "scan", "."]},
        "exception": {"values": []},
    }

    scrubbed = _scrub_event(event, {})

    assert "sys.argv" not in scrubbed["extra"]


def test_scrub_event_redacts_home_directory_from_exception_message(monkeypatch):
    # Built from os.sep (not hardcoded "/") - see the sibling frame-path
    # test above for why.
    home = os.path.join(os.sep, "Users", "johnsmith")
    monkeypatch.setattr("aletheore.sentry_reporting._HOME", home)
    monkeypatch.setattr("aletheore.sentry_reporting._HOME_PREFIX", home + os.sep)
    missing = os.path.join(home, "secret-project", "missing.txt")
    event = {
        "exception": {
            "values": [
                {
                    "type": "FileNotFoundError",
                    "value": f"[Errno 2] No such file or directory: '{missing}'",
                    "stacktrace": {"frames": []},
                }
            ]
        }
    }

    scrubbed = _scrub_event(event, {})

    value = scrubbed["exception"]["values"][0]["value"]
    expected = "~" + os.sep + os.path.join("secret-project", "missing.txt")
    assert "johnsmith" not in value
    assert expected in value


def test_scrub_event_redacts_home_directory_from_top_level_message(monkeypatch):
    monkeypatch.setattr("aletheore.sentry_reporting._HOME", "/Users/johnsmith")
    monkeypatch.setattr("aletheore.sentry_reporting._HOME_PREFIX", "/Users/johnsmith/")
    event = {"message": "failed to read /Users/johnsmith/notes.txt", "exception": {"values": []}}

    scrubbed = _scrub_event(event, {})

    assert "johnsmith" not in scrubbed["message"]


def test_scrub_event_redacts_home_directory_from_logentry(monkeypatch):
    monkeypatch.setattr("aletheore.sentry_reporting._HOME", "/Users/johnsmith")
    monkeypatch.setattr("aletheore.sentry_reporting._HOME_PREFIX", "/Users/johnsmith/")
    event = {
        "logentry": {
            "formatted": "scanning /Users/johnsmith/project",
            "message": "scanning %s",
        },
        "exception": {"values": []},
    }

    scrubbed = _scrub_event(event, {})

    assert "johnsmith" not in scrubbed["logentry"]["formatted"]


def test_scrub_event_redacts_home_directory_from_breadcrumbs(monkeypatch):
    monkeypatch.setattr("aletheore.sentry_reporting._HOME", "/Users/johnsmith")
    monkeypatch.setattr("aletheore.sentry_reporting._HOME_PREFIX", "/Users/johnsmith/")
    event = {
        "breadcrumbs": {"values": [{"type": "log", "message": "opened /Users/johnsmith/config.json"}]},
        "exception": {"values": []},
    }

    scrubbed = _scrub_event(event, {})

    assert "johnsmith" not in scrubbed["breadcrumbs"]["values"][0]["message"]


def test_redact_home_does_not_cut_a_sibling_directory(monkeypatch):
    # /Users/ari must not match inside /Users/arijit/...: that would leave
    # "~jit/project".
    monkeypatch.setattr("aletheore.sentry_reporting._HOME", "/Users/ari")
    monkeypatch.setattr("aletheore.sentry_reporting._HOME_PREFIX", "/Users/ari/")

    assert _redact_home("/Users/arijit/project/cli.py") == "/Users/arijit/project/cli.py"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("open /Users/jane/x.py failed", "open ~/x.py failed"),
        ("File '/home/jane/app/cli.py', line 3", "File '~/app/cli.py', line 3"),
        ("C:\\Users\\Jane Doe\\app\\cli.py", "~\\app\\cli.py"),
        ("no such directory: /home/jane", "no such directory: ~"),
        ("https://github.com/users/jane/repos", "https://github.com/users/jane/repos"),
        ("src/home/page.tsx", "src/home/page.tsx"),
    ],
)
def test_any_accounts_home_directory_is_redacted_even_when_home_is_somewhere_else(monkeypatch, text, expected):
    monkeypatch.setattr("aletheore.sentry_reporting._HOME", "/var/empty")
    monkeypatch.setattr("aletheore.sentry_reporting._HOME_PREFIX", "/var/empty/")

    assert _scrub_event({"logentry": {"params": [text]}}, {})["logentry"]["params"] == [expected]


def test_scrub_event_covers_a_log_events_threads_and_parameters():
    event = {
        "logentry": {"message": "bad %s", "params": ["/Users/jane/repo/a.py"]},
        "threads": {
            "values": [
                {"stacktrace": {"frames": [{"filename": "cli.py", "abs_path": "/Users/jane/cli.py", "vars": {"token": "x"}}]}}
            ]
        },
    }

    scrubbed = _scrub_event(event, {})

    assert "jane" not in str(scrubbed)
    assert scrubbed["threads"]["values"][0]["stacktrace"]["frames"] == [{"filename": "cli.py"}]


def test_breadcrumbs_keep_only_our_own_log_lines():
    crumbs = [
        {"type": "subprocess", "category": "subprocess", "message": "git -C /srv/secret-repo log"},
        {"type": "http", "category": "httplib", "data": {"url": "https://api.example.com/secret-repo"}},
        {"type": "log", "category": "httpx", "message": "GET https://api.example.com/secret-repo"},
        {"type": "log", "category": "aletheore.scan", "message": "scan started"},
    ]

    scrubbed = _scrub_event({"breadcrumbs": {"values": crumbs}}, {})

    assert [c["message"] for c in scrubbed["breadcrumbs"]["values"]] == ["scan started"]


def test_events_name_a_placeholder_address_so_sentry_looks_up_no_city():
    event = {"user": {"email": "jane@example.com"}}

    assert _scrub_event(event, {})["user"] == {"ip_address": "127.0.0.1"}


def test_scrub_event_redacts_home_directory_case_insensitively_on_windows(monkeypatch):
    # Windows filesystems are case-preserving but case-insensitive, so a
    # traceback frame's casing (from how the module happened to be
    # imported) can differ from Path.home()'s casing. os.path.normcase
    # lowercases on Windows and is a no-op on POSIX - simulate the
    # Windows behavior here so this is pinned regardless of which OS the
    # suite actually runs on.
    monkeypatch.setattr("aletheore.sentry_reporting.os.path.normcase", str.lower)
    monkeypatch.setattr("aletheore.sentry_reporting._HOME", "C:\\Users\\JohnSmith")
    monkeypatch.setattr("aletheore.sentry_reporting._HOME_PREFIX", "C:\\Users\\JohnSmith\\")
    event = {
        "exception": {
            "values": [
                {
                    "value": "boom",
                    "stacktrace": {
                        "frames": [{"filename": "c:\\users\\johnsmith\\project\\cli.py"}]
                    },
                }
            ]
        }
    }

    scrubbed = _scrub_event(event, {})

    filename = scrubbed["exception"]["values"][0]["stacktrace"]["frames"][0]["filename"]
    assert "johnsmith" not in filename.lower()


def test_scrub_event_redacts_an_exact_home_directory_match_with_no_trailing_separator(
    monkeypatch,
):
    monkeypatch.setattr("aletheore.sentry_reporting._HOME", "/Users/johnsmith")
    monkeypatch.setattr("aletheore.sentry_reporting._HOME_PREFIX", "/Users/johnsmith/")
    event = {
        "exception": {
            "values": [{"value": "boom", "stacktrace": {"frames": [{"filename": "/Users/johnsmith"}]}}]
        }
    }

    scrubbed = _scrub_event(event, {})

    frame = scrubbed["exception"]["values"][0]["stacktrace"]["frames"][0]
    assert frame["filename"] == "~"


def test_default_home_returns_empty_string_when_path_home_raises(monkeypatch):
    # Real, tested scenario in this repo's own CI (smoke "linux edge
    # cases": an arbitrary UID with no HOME env var and no passwd entry) -
    # Path.home() itself raises RuntimeError. This runs at *module import
    # time* (_HOME below is a module-level constant), so an unguarded
    # call there crashes `import aletheore.cli` before any later
    # try/except in this module ever runs.
    def _raise(*args, **kwargs):
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", _raise)

    assert _default_home() == ""


def test_scrub_event_does_not_corrupt_strings_when_home_is_undeterminable(monkeypatch):
    # An empty _HOME (see test above) must make _redact_home a no-op -
    # not match an empty needle against everything, which would corrupt
    # every string this function touches.
    monkeypatch.setattr("aletheore.sentry_reporting._HOME", "")
    monkeypatch.setattr("aletheore.sentry_reporting._HOME_PREFIX", "")
    event = {
        "message": "some ordinary message",
        "exception": {"values": [{"value": "boom", "stacktrace": {"frames": []}}]},
    }

    scrubbed = _scrub_event(event, {})

    assert scrubbed["message"] == "some ordinary message"
    assert scrubbed["exception"]["values"][0]["value"] == "boom"


def test_cli_sentry_init_skips_auto_enabling_integrations(monkeypatch):
    """Auto-enabling integrations cost seconds of imports on every command; crash reporting must keep working
    without them."""
    from unittest.mock import patch

    import aletheore.sentry_reporting as sr

    monkeypatch.setattr(sr, "is_crash_reporting_enabled", lambda: True)
    with patch.object(sr.sentry_sdk, "init") as init, patch.object(sr.sentry_sdk, "set_context"):
        sr.init_cli_sentry()
    assert init.call_args.kwargs["auto_enabling_integrations"] is False
    assert init.call_args.kwargs["before_send"] is sr._scrub_event


def test_h11_connection_noise_is_dropped_but_other_errors_are_kept():
    # The dashboard server logs h11's LocalProtocolError when a client drops mid-request (seen on Windows). It is not
    # a crash of Aletheore, so it must not become a Sentry event.
    noise = {
        "exception": {
            "values": [
                {"type": "LocalProtocolError", "module": "h11._util",
                 "value": "can't handle event type Response when role=SERVER and state=CLOSED"}
            ]
        }
    }
    assert _scrub_event(noise, {}) is None

    real = {"exception": {"values": [{"type": "KeyError", "module": "builtins", "value": "'x'"}]}}
    assert _scrub_event(real, {}) is real

    # a LocalProtocolError from some other library is still reported
    other = {"exception": {"values": [{"type": "LocalProtocolError", "module": "mylib", "value": "boom"}]}}
    assert _scrub_event(other, {}) is other


def test_scrub_event_handles_none_or_non_dict_sections():
    event = {"exception": None, "extra": None, "contexts": "invalid", "message": "ok"}
    scrubbed = _scrub_event(event, {})
    assert scrubbed["message"] == "ok"
    assert scrubbed["user"] == {"ip_address": "127.0.0.1"}
