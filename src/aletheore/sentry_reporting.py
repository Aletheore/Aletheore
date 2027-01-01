"""Sentry crash reporting for the local CLI (src/aletheore). Deliberately
separate from the backend's github-app/app_server/sentry_config.py, not a
shared import: different Sentry project (aletheore-cli vs aletheore),
different trust model (this DSN ships inside a public PyPI package, so it
stays a module constant here rather than reading SENTRY_DSN from the
environment the way the backend does), and a different scrub policy - see
docs/superpowers/specs/2026-10-06-cli-crash-reporting-design.md.
"""
from __future__ import annotations

import importlib.metadata
import logging
import os
import platform
import re
import sys
from pathlib import Path

from aletheore._lazy import lazy_module
from aletheore.preferences import (
    has_shown_crash_reporting_notice,
    is_crash_reporting_enabled,
    mark_crash_reporting_notice_shown,
)

sentry_sdk = lazy_module("sentry_sdk")

_CLI_SENTRY_DSN = (
    "https://2db08ff31f604202c9bccb356383f072@"
    "o4512209917444096.ingest.de.sentry.io/4512209960173648"
)

def _default_home() -> str:
    try:
        return str(Path.home())
    except RuntimeError:
        # Path.home() itself can raise - not just resolve to something
        # unwritable - when there is no HOME env var and no passwd entry
        # (e.g. a process running as an arbitrary UID with neither, a
        # real scenario this repo's own CI smoke suite exercises). This
        # runs at *module import time* (_HOME below), so an unguarded
        # call here would crash `import aletheore.cli` itself. An empty
        # _HOME makes _redact_home a safe no-op (guarded below) - there
        # is no meaningful home path to redact when one can't be
        # determined in the first place.
        return ""


_HOME = _default_home()
# Anchored on a real path separator so a bare prefix match can never land
# mid-name - /Users/ari must never match inside /Users/arijit/... (a real
# finding from final review: a plain str.startswith/.replace on _HOME
# alone has exactly this false-positive).
_HOME_PREFIX = _HOME + os.sep if _HOME else ""


def _redact_home(text: object) -> object:
    """Replace every occurrence of the real home directory - anchored on
    the trailing path separator - with ~, anywhere in a string: a frame's
    filename, but also free text like an exception message ("No such file
    or directory: '/Users/alice/project/x.py'") or a log/breadcrumb
    message, which embed the path mid-string rather than as the whole
    value.

    Matched via os.path.normcase (a no-op on POSIX, lowercasing on
    Windows): Windows filesystems are case-preserving but
    case-insensitive, so a traceback frame's casing - set by however the
    module happened to be imported - can differ from Path.home()'s own
    casing, and a plain case-sensitive match would silently fail to
    redact it there.
    """
    if not isinstance(text, str) or not text or not _HOME:
        # not _HOME: no home directory could be determined at all (see
        # _default_home) - there's nothing to redact, and critically, an
        # empty _HOME_PREFIX would make `needle` below an empty string,
        # which is a substring of everything and would corrupt every
        # string this function touches.
        return text

    haystack = os.path.normcase(text)
    if haystack == os.path.normcase(_HOME):
        return "~"

    needle = os.path.normcase(_HOME_PREFIX)
    if needle not in haystack:
        return text

    pieces = []
    pos = 0
    while True:
        idx = haystack.find(needle, pos)
        if idx == -1:
            pieces.append(text[pos:])
            break
        pieces.append(text[pos:idx])
        pieces.append("~" + os.sep)
        pos = idx + len(needle)
    return "".join(pieces)


def _is_connection_noise(event: dict) -> bool:
    """h11's LocalProtocolError ("can't handle event type Response when role=SERVER and state=CLOSED") is what the
    local dashboard server logs when a client drops the connection mid-request, most often on Windows. It is not a
    crash of Aletheore and nothing in it is actionable."""
    for exc_value in _values(event.get("exception")):
        if exc_value.get("type") == "LocalProtocolError" and str(exc_value.get("module", "")).startswith("h11"):
            return True
    return False


# Any account's home directory, not only this process's own: under sudo, a sandboxed HOME, or a Python installed for
# another account, paths hold a user name that Path.home() does not know. Windows account names may contain spaces, so
# the name runs to the next separator; without one it ends at whitespace. Not preceded by a word character, so a URL
# such as github.com/users/x is left alone.
_ANY_HOME = re.compile(
    r"""(?<![\w.~-])(?:[A-Za-z]:[\\/]+(?i:users)|/Users|/home)[\\/]+(?:[^\\/"'\n<>|:]+(?=[\\/])|[^\\/\s"'<>|:]+)"""
)
# HTTP client log lines name the hosts and repositories a command talked to.
_BREADCRUMB_LOGGERS_DROPPED = ("httpx", "httpcore", "urllib3")


def _redact_all(value: object) -> object:
    """Redact home directories in every string of an event, wherever the SDK put it. Naming fields one by one missed
    the ones that only some events have (logentry.params, a log event's threads)."""
    if isinstance(value, str):
        return _ANY_HOME.sub("~", str(_redact_home(value)))
    if isinstance(value, dict):
        return {key: _redact_all(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_all(item) for item in value]
    return value


def _values(section: object) -> list[dict]:
    """The entries of an exception, threads or breadcrumbs section, which is {"values": [...]} or a bare list."""
    if isinstance(section, dict):
        section = section.get("values")
    return [item for item in section if isinstance(item, dict)] if isinstance(section, (list, tuple)) else []


def _scrub_frames(holder: dict) -> None:
    for frame in (holder.get("stacktrace") or {}).get("frames") or []:
        frame.pop("vars", None)
        # The absolute path adds only where this machine keeps its files; filename and module already say which code
        # it is. Without abs_path Sentry shows filename.
        frame.pop("abs_path", None)


def _keep_breadcrumb(crumb: dict) -> bool:
    """Only our own log lines. The SDK also records subprocess command lines and HTTP requests, which name the
    repository being scanned."""
    return crumb.get("type") == "log" and str(crumb.get("category", "")).split(".")[0] not in _BREADCRUMB_LOGGERS_DROPPED


def _scrub_event(event: dict, hint: dict) -> dict | None:
    """Strip anything that identifies the user or their machine, while
    keeping the OS/Python-version signal this feature exists to collect.
    Returns None (the event is dropped) for dashboard connection noise.
    """
    if _is_connection_noise(event):
        return None
    for key in ("request", "server_name", "user"):
        event.pop(key, None)
    # The default ArgvIntegration attaches the full argv - including
    # absolute paths, repo names, and any free-text query arguments - to
    # every event. Dropping it entirely (rather than trying to redact
    # each argument) is the only way to not leak whatever a user typed.
    extra = event.get("extra")
    if isinstance(extra, dict):
        extra.pop("sys.argv", None)

    contexts = event.get("contexts")
    device = contexts.get("device") if isinstance(contexts, dict) else None
    if isinstance(device, dict):
        device.pop("name", None)

    if "breadcrumbs" in event:
        event["breadcrumbs"] = {"values": [c for c in _values(event["breadcrumbs"]) if _keep_breadcrumb(c)]}

    # A log event carries its stack under threads, not exception.
    for holder in [event, *_values(event.get("exception")), *_values(event.get("threads"))]:
        _scrub_frames(holder)

    # Sentry looks up a city from the address a report arrives from unless the
    # report names one, so name one that has no location. (The SDK's infer_ip
    # setting hides the address but not the city.)
    event["user"] = {"ip_address": "127.0.0.1"}

    redacted = _redact_all(event)
    event.clear()
    event.update(redacted)
    return event


def init_cli_sentry() -> None:
    """No-op if crash reporting is disabled (preferences.py) - checked
    fresh on every call, not cached, so a mid-session
    `aletheore config crash-reporting off` takes effect on the CLI's next
    invocation with no reinstall needed.
    """
    if not is_crash_reporting_enabled():
        return

    from sentry_sdk.integrations.logging import LoggingIntegration

    sentry_sdk.init(
        dsn=_CLI_SENTRY_DSN,
        environment="production",
        release=f"aletheore-cli@{importlib.metadata.version('aletheore')}",
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "off"}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "stack_frame_variables": False,
        },
        before_send=_scrub_event,
        traces_sample_rate=0,
        # Auto-enabling integrations import ~100 optional framework adapters (django, flask, celery, ...) one by
        # one, which took 3.5-6s on every `aletheore` command (a query itself needs ~0.05s). The CLI uses none of
        # those frameworks; the default integrations (excepthook, atexit flush, logging, ...) stay on, so crash
        # reports are unchanged.
        auto_enabling_integrations=False,
        integrations=[
            LoggingIntegration(level=logging.INFO, event_level=logging.ERROR)
        ],
    )
    # Final-review finding: the SDK does not reliably attach an os context
    # on its own in this configuration - the OS/Python-version signal is
    # the entire point of this feature, so set it explicitly rather than
    # trust an SDK default that was empirically found missing.
    sentry_sdk.set_context(
        "os", {"name": platform.system(), "version": platform.release()}
    )


def start_council_reporting(notice: bool = True) -> bool:
    """Reporting for a process that runs Council, whose reports hold no text at all (council/crash_reports.py).
    Same switch and one-time notice as the rest of the CLI. Returns whether reporting is on."""
    if not is_crash_reporting_enabled():
        return False
    if notice and not has_shown_crash_reporting_notice():
        print(
            "Aletheore monitors for crashes only - never general usage - to help fix bugs. Reports from Council "
            "never include messages or room details. Disable with `aletheore config crash-reporting off`.",
            file=sys.stderr,
        )
        mark_crash_reporting_notice_shown()
    from aletheore.council.crash_reports import start

    return start(_CLI_SENTRY_DSN, "council")
