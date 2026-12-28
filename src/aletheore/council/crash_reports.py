"""Crash reports for Council: what failed and where in the code, never what anyone said.

Rooms are private and may be sealed, and an error's text can quote a message, an invitation link, a token or an address. So a report is
built from a short list of allowed fields instead of having bad ones removed: a field nobody thought about is left out, not sent.

This file imports nothing else from Aletheore, because the registry image holds only the council package."""

from __future__ import annotations

import importlib.metadata
import logging
import ntpath
import threading
import time

WITHHELD = "(text withheld)"
REPEAT_AFTER_S = 3600.0
_KEEP = ("event_id", "timestamp", "platform", "level", "logger", "release", "environment", "sdk", "tags")
_KEEP_FRAME = ("module", "function", "lineno", "in_app")

_last_report: dict[str, float] = {}
_lock = threading.Lock()


def _frames(holder: dict) -> dict | None:
    stacktrace = holder.get("stacktrace")
    frames = stacktrace.get("frames") if isinstance(stacktrace, dict) else None
    if not isinstance(frames, (list, tuple)) or not frames:
        return None
    kept = []
    for frame in frames:
        if not isinstance(frame, dict):
            continue
        small = {key: frame[key] for key in _KEEP_FRAME if key in frame}
        # Normally relative to the import path; a script's own path is absolute and would show where it is kept. ntpath splits on
        # both kinds of separator.
        name = str(frame.get("filename") or "")
        small["filename"] = ntpath.basename(name) if name.startswith(("/", "\\")) or name[1:2] == ":" else name
        kept.append(small)
    return {"frames": kept} if kept else None


def _values(section: object) -> list[dict]:
    if isinstance(section, dict):
        section = section.get("values")
    return [item for item in section if isinstance(item, dict)] if isinstance(section, (list, tuple)) else []


def scrub(event: dict, _hint: dict) -> dict:
    """Sentry's before_send: a new event with only the allowed parts of this one."""
    small: dict = {key: event[key] for key in _KEEP if key in event}
    # Sentry looks up a city from the address a report arrives from unless the report names one, so name one with no location.
    small["user"] = {"ip_address": "127.0.0.1"}
    contexts = event.get("contexts")
    contexts = contexts if isinstance(contexts, dict) else {}
    small["contexts"] = {name: {k: v for k, v in contexts[name].items() if k in ("name", "version")}
                         for name in ("os", "runtime") if isinstance(contexts.get(name), dict)}
    errors = []
    for error in _values(event.get("exception")):
        item = {"type": error.get("type"), "module": error.get("module"), "value": WITHHELD}
        if stack := _frames(error):
            item["stacktrace"] = stack
        errors.append(item)
    if errors:
        small["exception"] = {"values": errors}
    else:
        small["logentry"] = {"formatted": WITHHELD}
        threads = [{"stacktrace": stack} for thread in _values(event.get("threads")) if (stack := _frames(thread))]
        if threads:
            small["threads"] = {"values": threads}
    return small


def start(dsn: str, component: str) -> bool:
    """Turn reporting on for this process. Never raises: reporting must not be the reason Council does not start."""
    if not dsn:
        return False
    try:
        import sentry_sdk
        from sentry_sdk.integrations.logging import LoggingIntegration

        sentry_sdk.init(
            dsn=dsn,
            environment="production",
            release=f"aletheore-cli@{importlib.metadata.version('aletheore')}",
            before_send=scrub,
            traces_sample_rate=0,
            max_breadcrumbs=0,
            data_collection={"user_info": False, "stack_frame_variables": False},
            auto_enabling_integrations=False,
            integrations=[LoggingIntegration(level=None, event_level=logging.ERROR)],
        )
        sentry_sdk.get_global_scope().set_tag("component", component)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("crash reporting could not start; continuing without it")
        return False
    return True


def report(exc: BaseException) -> bool:
    """Send one error if reporting is on. Never raises."""
    try:
        import sentry_sdk

        return sentry_sdk.capture_exception(exc) is not None
    except Exception:  # noqa: BLE001
        return False


def report_repeating(exc: BaseException, where: str) -> bool:
    """Like report, for loops that fail again every minute while something is down: once an hour per place and type."""
    key, now = f"{where}:{type(exc).__name__}", time.monotonic()
    with _lock:
        last = _last_report.get(key)
        if last is not None and now - last < REPEAT_AFTER_S:
            return False
        _last_report[key] = now
    return report(exc)
