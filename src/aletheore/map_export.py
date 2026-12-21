"""A self-contained copy of the architecture map: one HTML file with the page, its styles and script, and a snapshot
of the answers the page asks the server for. It opens offline with no server. Only what the scan knows is embedded:
source text comes through the same guarded reader as the live page, never from outside the scanned file list."""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import parse_qsl, quote

from starlette.testclient import TestClient

from aletheore.dashboard import _STATIC_DIR, build_app
from aletheore.map_model import LENSES

HASH_KEYS = ("n", "f", "fn", "lens", "dir")
_LENS_VALUES = set(LENSES)
_DIR_VALUES = {"breaks", "depends_on"}
SOURCE_BUDGET = 4_000_000  # bytes of embedded source text; the hottest files come first
_ENCODE_SAFE = "-_.!~*'()"  # what JavaScript's encodeURIComponent leaves alone


def format_hash(state: dict) -> str:
    parts = [f"{k}={quote(str(state[k]), safe=_ENCODE_SAFE)}" for k in HASH_KEYS if state.get(k)]
    return "#" + "&".join(parts) if parts else ""


def parse_hash(text: str) -> dict:
    """The view encoded in a URL fragment; unknown keys and invalid lens or direction values are ignored."""
    out: dict[str, str] = {}
    for key, value in parse_qsl((text or "").lstrip("#"), keep_blank_values=False):
        if key in HASH_KEYS and value:
            out[key] = value
    if out.get("lens") not in _LENS_VALUES:
        out.pop("lens", None)
    if out.get("dir") not in _DIR_VALUES:
        out.pop("dir", None)
    return out


def _enc(value: str) -> str:
    return quote(value, safe=_ENCODE_SAFE)


def _embed_json(data) -> str:
    """JSON that is safe inside a <script> block: every "<" is written as \\u003c, so no source text (an old
    `<!--[if IE]><script>`, a `</script>`) can open a comment or close the block early."""
    return json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")


def _hottest_first(nodes: list[dict]) -> list[dict]:
    """Nodes in the order their source should be embedded when the size budget cannot cover everything."""
    return sorted(nodes, key=lambda n: (-(n.get("secrets") or 0), -(n.get("churn") or 0), n.get("id") or ""))


def _hide_tool_names(evidence: dict | None) -> None:
    """A saved page is shared: it carries a count of the checks that ran, never the names of the tools behind them,
    and no contributor's email address."""
    git = (evidence or {}).get("git_activity")
    if isinstance(git, dict) and isinstance(git.get("ownership"), list):
        # Repository-level ownership carries each contributor's email; a page someone forwards should not.
        git["ownership"] = [
            {k: v for k, v in owner.items() if k != "email"} if isinstance(owner, dict) else owner
            for owner in git["ownership"]
        ]
    analysis = ((evidence or {}).get("security") or {}).get("static_analysis")
    if not isinstance(analysis, dict):
        return
    analysis["tools_run_count"] = len(analysis.pop("tools_run", None) or [])
    # The findings themselves reach the page through /api/findings, which already hides the tool and its rule id.
    analysis.pop("findings", None)
    skipped = analysis.get("tools_skipped")
    if isinstance(skipped, list):
        # The reason text names the tool too ("semgrep disabled (ALETHEORE_DISABLE_SEMGREP is set)").
        analysis["tools_skipped"] = [
            {"tool": "check", "reason": "did not run"} if isinstance(item, dict) else "did not run"
            for item in skipped
        ]
    if analysis.get("reason"):
        analysis["reason"] = "not run"


def export_html(repo_path: Path, out: Path, *, include_source: bool = True) -> Path:
    repo_path = Path(repo_path)
    client = TestClient(build_app(repo_path), base_url="http://127.0.0.1")
    snapshot: dict[str, object] = {}

    def grab(url: str) -> dict | None:
        response = client.get(url)
        if response.status_code != 200:
            return None
        snapshot[url] = response.json()
        return snapshot[url]

    first = None
    for lens in LENSES:
        body = grab(f"/api/map?lens={lens}")
        first = first or body
    if first is None:
        raise RuntimeError("There is no usable scan to export. Run 'aletheore scan' first.")

    grab("/api/findings")
    grab("/api/endpoints")
    # The unified navigation pages use the same summary/history feeds as the classic dashboard.
    _hide_tool_names(grab("/api/evidence"))
    grab("/api/history")
    budget = SOURCE_BUDGET if include_source else 0
    for node in _hottest_first(first["nodes"]):
        for direction in ("breaks", "depends_on"):
            grab(f"/api/impact?id={_enc(node['id'])}&dir={direction}")
        detail = grab(f"/api/node?id={_enc(node['id'])}")
        for f in (detail or {}).get("files", []):
            if budget <= 0:
                break
            body = grab(f"/api/source?path={_enc(f['path'])}")
            if body is not None:
                budget -= len(json.dumps(body))

    page = (_STATIC_DIR / "map.html").read_text(encoding="utf-8")
    css = (_STATIC_DIR / "map.css").read_text(encoding="utf-8")
    js = (_STATIC_DIR / "map.js").read_text(encoding="utf-8")
    snapshot["__meta__"] = {"source": include_source}
    data = _embed_json(snapshot)
    script = js.replace("</script", "<\\/script")
    page = page.replace('<link rel="icon" href="/favicon.ico">', "")
    # The classic dashboard and the favicon do not exist in a single saved file: drop the links that would point nowhere.
    page = re.sub(r'<img src="/favicon\.ico"[^>]*>', "", page)
    page = re.sub(r'<a href="/classic[^"]*">[^<]*</a>', "", page)
    page = page.replace("<h6>Evidence</h6>", "").replace("<h6>Other</h6>", "")
    page = page.replace('<link rel="stylesheet" href="/static/map.css">', f"<style>{css}</style>")
    page = page.replace(
        '<script src="/static/map.js"></script>',
        f"<script>window.__SNAPSHOT__ = {data};</script>\n<script>{script}</script>",
    )
    if not include_source:
        page = page.replace("<body", '<body data-export="no-source"', 1)
    out = Path(out)
    out.write_text(page, encoding="utf-8")
    return out
