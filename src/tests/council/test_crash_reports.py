"""What Council may send when it crashes: error types and places in the code, never anything anyone said."""

import json
import sys

import pytest
import sentry_sdk
from sentry_sdk.transport import Transport

from aletheore import sentry_reporting
from aletheore.council import cli, crash_reports

PRIVATE_TEXT = "invite-7Q2M for jane at /Users/jane/plans.md"


class Capture(Transport):
    def __init__(self):
        super().__init__()
        self.events = []

    def capture_envelope(self, envelope):
        self.events += [i.payload.json for i in envelope.items if i.data_category == "error"]


@pytest.fixture
def sent(monkeypatch):
    assert crash_reports.start("https://examplePublicKey@o0.ingest.sentry.io/0", "council")
    capture = Capture()
    sentry_sdk.get_client().transport = capture
    monkeypatch.setattr(crash_reports, "_last_report", {})
    yield capture.events
    sentry_sdk.get_global_scope().set_client(None)


def fail():
    message = PRIVATE_TEXT  # noqa: F841 - a local variable must not be sent either
    raise RuntimeError(PRIVATE_TEXT)


def error():
    try:
        fail()
    except RuntimeError as exc:
        return exc


def test_a_report_says_what_failed_and_where_but_holds_no_text(sent):
    sentry_sdk.add_breadcrumb(message=PRIVATE_TEXT)
    sentry_sdk.set_extra("room", PRIVATE_TEXT)
    assert crash_reports.report(error())
    [event] = sent
    text = json.dumps(event)
    for leak in ("7Q2M", "jane", "plans.md"):
        assert leak not in text
    [failure] = event["exception"]["values"]
    assert failure["type"] == "RuntimeError" and failure["stacktrace"]["frames"][-1]["function"] == "fail"
    assert event["tags"]["component"] == "council" and event["user"] == {"ip_address": "127.0.0.1"}


def test_an_error_log_line_is_sent_without_its_text(sent):
    import logging

    logging.getLogger("aletheore.council.x").error("could not deliver %s", PRIVATE_TEXT)
    [event] = sent
    assert "jane" not in json.dumps(event) and event["logger"] == "aletheore.council.x"


def test_a_field_nobody_thought_about_is_left_out():
    assert "new_field" not in crash_reports.scrub({"event_id": "1", "new_field": PRIVATE_TEXT}, {})


def test_scrub_handles_non_dict_contexts_stacktrace_and_frames():
    event = {
        "event_id": "2",
        "contexts": "not-a-dict",
        "exception": {
            "values": [
                {"type": "ValueError", "stacktrace": "bad"},
                {"type": "RuntimeError", "stacktrace": {"frames": [None, "bad", {"filename": "/tmp/a.py", "lineno": 1}]}},
            ]
        },
    }
    scrubbed = crash_reports.scrub(event, {})
    assert scrubbed["contexts"] == {}
    values = scrubbed["exception"]["values"]
    assert "stacktrace" not in values[0]
    assert values[1]["stacktrace"] == {"frames": [{"lineno": 1, "filename": "a.py"}]}


def test_a_scripts_own_absolute_path_is_cut_to_its_name():
    for path in ("/Users/jane/x/run.py", "C:\\Users\\jane\\x\\run.py"):
        frames = {"frames": [{"filename": path, "abs_path": path}]}
        assert crash_reports._frames({"stacktrace": frames}) == {"frames": [{"filename": "run.py"}]}


def test_a_loop_that_keeps_failing_is_reported_once_an_hour(sent, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(crash_reports.time, "monotonic", lambda: now[0])
    assert crash_reports.report_repeating(error(), "sweep") and not crash_reports.report_repeating(error(), "sweep")
    assert crash_reports.report_repeating(error(), "pool")
    now[0] += crash_reports.REPEAT_AFTER_S
    assert crash_reports.report_repeating(error(), "sweep") and len(sent) == 3


def test_no_address_means_no_reporting():
    assert crash_reports.start("", "council-registry") is False


def test_the_council_command_reports_a_crash_and_still_fails(sent, monkeypatch, capsys):
    monkeypatch.setattr(sentry_reporting, "start_council_reporting", lambda: True)
    monkeypatch.setattr(cli, "app", fail)
    with pytest.raises(RuntimeError):
        cli.run()
    assert len(sent) == 1 and "crash was reported" in capsys.readouterr().err

    def no_network():
        raise ConnectionError("down")

    monkeypatch.setattr(cli, "app", no_network)
    with pytest.raises(ConnectionError):
        cli.run()
    assert len(sent) == 1  # the person's network, not a bug


def test_a_crashed_full_screen_app_is_reported(sent):
    class Screen:
        _exception = None

        def run(self):
            self._exception = error()

    cli._run_screen(Screen())
    assert len(sent) == 1


def test_council_obeys_the_opt_out(monkeypatch):
    monkeypatch.setenv("ALETHEORE_CRASH_REPORTING", "0")
    monkeypatch.setattr(crash_reports, "start", lambda *a: pytest.fail("started"))
    assert sentry_reporting.start_council_reporting() is False


def test_aletheore_council_uses_the_text_free_reports(monkeypatch):
    from aletheore import cli as main_cli

    started = []
    monkeypatch.setattr(main_cli, "start_council_reporting", lambda notice=True: started.append(notice))
    monkeypatch.setattr(main_cli, "init_cli_sentry", lambda: pytest.fail("ordinary reports were started"))
    monkeypatch.setattr(main_cli, "app", lambda: None)
    monkeypatch.setattr(sys, "argv", ["aletheore", "council", "rooms"])
    main_cli.main()
    assert started == [False]
