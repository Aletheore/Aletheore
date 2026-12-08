"""Run each sample app under OpenTelemetry, drive it with its scripted requests and
record the OTLP JSON it exported plus the ground truth the app itself reported.

    python generate.py [app ...]        # default: every directory under apps/

Writes data/<app>/traces.jsonl and data/<app>/truth.json. The committed data lets
score.py run without any toolchain; rerun this to regenerate it.
"""
import json
import os
import signal
import socket
import subprocess  # nosec B404 - runs the sample apps' own build and start commands
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import collector

HERE = Path(__file__).parent
COLLECTOR_PORT = 4399


def wait_port(port: int, timeout: float = 90) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.3)
    raise RuntimeError(f"port {port} never opened")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # ground truth is the first response, not wherever a redirect leads


_opener = urllib.request.build_opener(_NoRedirect)


def send(base: str, method: str, path: str, trace_id: str) -> tuple[int, dict]:
    req = urllib.request.Request(base + path, method=method, data=b"{}" if method in ("POST", "PUT", "PATCH") else None)
    req.add_header("traceparent", f"00-{trace_id}-{uuid.uuid4().hex[:16]}-01")
    req.add_header("Content-Type", "application/json")
    try:
        resp = _opener.open(req, timeout=10)
    except urllib.error.HTTPError as exc:
        resp = exc
    return resp.status, {k.lower(): v for k, v in resp.headers.items()}


def run_app(name: str) -> None:
    app_dir = HERE / "apps" / name
    cfg = json.loads((app_dir / "app.json").read_text())
    if "base" in cfg:  # a variant: same app, different instrumentation/config
        base = json.loads((HERE / "apps" / cfg["base"] / "app.json").read_text())
        app_dir = HERE / "apps" / cfg["base"]
        cfg = {**base, **{k: v for k, v in cfg.items() if k != "base"}}
    out_dir = HERE / "data" / name
    out_dir.mkdir(parents=True, exist_ok=True)
    traces = out_dir / "traces.jsonl"
    traces.write_text("")
    for cmd in cfg.get("setup", []):
        subprocess.run(cmd, cwd=app_dir, check=True)  # nosec B603 - cmd is from the committed apps/*/app.json
    server = collector.serve(COLLECTOR_PORT, str(traces))
    collector_url = f"http://127.0.0.1:{COLLECTOR_PORT}"
    env = dict(os.environ, OTEL_COLLECTOR=collector_url)
    env.update({k: v.replace("{collector}", collector_url) for k, v in cfg.get("env", {}).items()})
    cmd = [c.replace("{python}", sys.executable).replace("{port}", str(cfg["port"])) for c in cfg["cmd"]]
    proc = subprocess.Popen(cmd, cwd=app_dir, env=env)  # nosec B603 - cmd is from the committed apps/*/app.json
    truth = []
    try:
        wait_port(cfg["port"])
        time.sleep(1)
        base = f"http://127.0.0.1:{cfg['port']}"
        for method, path in json.loads((app_dir / "requests.json").read_text()):
            trace_id = uuid.uuid4().hex
            status, headers = send(base, method, path, trace_id)
            truth.append({
                "trace_id": trace_id, "method": method, "path": path, "status": status,
                "route": headers.get("x-truth-route"), "handler": headers.get("x-truth-handler"),
                "file": headers.get("x-truth-file"),
            })
        time.sleep(cfg.get("settle", 0))  # apps that exit on SIGINT without flushing need their batch interval to pass first
    finally:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
        time.sleep(1)
        server.shutdown()
        server.server_close()
    (out_dir / "truth.json").write_text(json.dumps(truth, indent=1) + "\n")
    print(f"{name}: {len(truth)} requests, {sum(1 for _ in traces.open())} exports")


if __name__ == "__main__":
    names = sys.argv[1:] or sorted(p.name for p in (HERE / "apps").iterdir() if (p / "app.json").exists())
    for n in names:
        run_app(n)
