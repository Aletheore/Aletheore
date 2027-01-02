"""Bounded audit trail for network attempts made during an AIR scan.

Python's audit events expose DNS lookups, socket connection attempts, and
child-process launches. The hook deliberately records only host/port and
executable basenames; URLs, arguments, credentials, and repository content
are excluded. Native child-process socket traffic is outside Python's audit
hook and is reported as a coverage limitation rather than inferred.
"""

from __future__ import annotations

import contextvars
import functools
import inspect
import ipaddress
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
from threading import Lock
from typing import Any, Callable

_MAX_AUDIT_RECORDS = 2_000
_ACTIVE_CAPTURE: contextvars.ContextVar["_Capture | None"] = contextvars.ContextVar(
    "aletheore_network_audit_capture", default=None
)
_HOOK_INSTALLED = False


class _Capture:
    def __init__(self) -> None:
        self.attempts: list[dict[str, Any]] = []
        self.processes: list[str] = []
        self.dropped_attempts = 0
        self.dropped_processes = 0
        self._lock = Lock()

    def network_attempt(self, event: str, host: object, port: object = None) -> None:
        if isinstance(host, bytes):
            host = host.decode("utf-8", errors="replace")
        record: dict[str, Any] = {"event": event}
        if isinstance(host, str):
            record["host"] = host[:255]
        if isinstance(port, (int, str)):
            record["port"] = port if isinstance(port, int) else port[:32]
        with self._lock:
            if len(self.attempts) >= _MAX_AUDIT_RECORDS:
                self.dropped_attempts += 1
                return
            self.attempts.append(record)

    def process_launch(self, executable: object) -> None:
        if isinstance(executable, (str, bytes, os.PathLike)):
            process = Path(os.fsdecode(executable)).name[:255]
            with self._lock:
                if len(self.processes) >= _MAX_AUDIT_RECORDS:
                    self.dropped_processes += 1
                    return
                self.processes.append(process)

    def report(
        self,
        configured_services: list[str] | None = None,
        expected_domains: list[str] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            attempts = list(self.attempts)
            processes = list(self.processes)
            dropped_attempts = self.dropped_attempts
            dropped_processes = self.dropped_processes
        expected = {domain.rstrip(".").lower() for domain in (expected_domains or [])}
        unplanned_dns = []
        for attempt in attempts:
            if attempt.get("event") != "dns_lookup" or not isinstance(attempt.get("host"), str):
                continue
            host = attempt["host"].rstrip(".").lower()
            try:
                ipaddress.ip_address(host)
                is_expected = False
            except ValueError:
                is_expected = any(host == domain or host.endswith("." + domain) for domain in expected)
            if not is_expected:
                unplanned_dns.append(dict(attempt))
        return {
            "checked": True,
            "scope": (
                "Python-process audit events; unexpected DNS lookups are compared with configured service domains. "
                "Native child-process network traffic and connections served from DNS caches are not observed."
            ),
            "configured_services": configured_services or [],
            "expected_domains": sorted(expected),
            "attempts": attempts,
            "unplanned_dns_lookups": unplanned_dns,
            # Concurrent scanners can launch helper processes in a
            # scheduler-dependent order and some external tools launch a
            # varying number of same-name helpers. The audit's contract is
            # which executable names appeared, not a process count.
            "external_processes": sorted(set(processes)),
            "dropped_attempts": dropped_attempts,
            "dropped_processes": dropped_processes,
        }


class ContextPropagatingThreadPoolExecutor(ThreadPoolExecutor):
    """Thread pool that carries the caller's context, including scan audit state."""

    def submit(self, fn, /, *args, **kwargs):
        context = copy_context()
        return super().submit(context.run, fn, *args, **kwargs)


def _audit_event(event: str, args: tuple[Any, ...]) -> None:
    capture = _ACTIVE_CAPTURE.get()
    if capture is None:
        return
    if event in {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"} and args:
        capture.network_attempt("dns_lookup", args[0], args[1] if len(args) > 1 else None)
    elif event in {"socket.connect", "socket.connect_ex", "socket.sendto"}:
        address_index = 2 if event == "socket.sendto" else 1
        if len(args) <= address_index:
            return
        address = args[address_index]
        event_name = "socket_sendto" if event == "socket.sendto" else "socket_connect"
        if isinstance(address, tuple):
            capture.network_attempt(event_name, address[0] if address else None, address[1] if len(address) > 1 else None)
        elif isinstance(address, (str, bytes)):
            capture.network_attempt(event_name, address)
    elif event == "subprocess.Popen" and args:
        capture.process_launch(args[0])


def _install_hook() -> None:
    global _HOOK_INSTALLED
    if not _HOOK_INSTALLED:
        sys.addaudithook(_audit_event)
        _HOOK_INSTALLED = True


def with_network_audit(function: Callable[..., dict]) -> Callable[..., dict]:
    """Attach the bounded scan-time network ledger to a returned AIR object."""
    _install_hook()

    @functools.wraps(function)
    def wrapped(*args: Any, **kwargs: Any) -> dict:
        capture = _Capture()
        token = _ACTIVE_CAPTURE.set(capture)
        try:
            evidence = function(*args, **kwargs)
        finally:
            _ACTIVE_CAPTURE.reset(token)
        if isinstance(evidence, dict):
            security = evidence.get("security")
            if isinstance(security, dict):
                try:
                    arguments = inspect.signature(function).bind_partial(*args, **kwargs)
                    arguments.apply_defaults()
                    from aletheore.network_plan import scan_network_plan

                    plan = scan_network_plan(
                        vulnerabilities=bool(arguments.arguments.get("check_vulnerabilities", False)),
                        licenses=bool(arguments.arguments.get("check_licenses", False)),
                        static_analysis=bool(arguments.arguments.get("check_static_analysis", False)),
                    )
                    enabled = [item for item in plan if item.get("enabled")]
                    configured = [item["service"] for item in enabled]
                    expected_domains = sorted({
                        domain
                        for item in enabled
                        for domain in item.get("domains", [])
                        if isinstance(domain, str) and domain
                    })
                except Exception:  # noqa: BLE001 - optional audit disclosure must not fail a scan
                    configured = []
                    expected_domains = []
                security["network_access_audit"] = capture.report(configured, expected_domains)
        return evidence

    return wrapped
