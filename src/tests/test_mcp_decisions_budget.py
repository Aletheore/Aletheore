"""aletheore_decisions applies the MCP output budget and can be paged (#2197)."""

import asyncio
import json

import toon

from aletheore.mcp_server import build_server


def _call(server, name, arguments):
    result = asyncio.run(server.call_tool(name, arguments))
    text = result.content[0].text
    try:
        return text, json.loads(text)["result"]
    except json.JSONDecodeError:
        return text, toon.decode(text)["result"]


def _repo(tmp_path, comments):
    (tmp_path / "app.py").write_text("".join(f"# NOTE: reason number {i} " + "x" * 200 + "\n" for i in range(comments)))
    return tmp_path


def test_a_large_report_is_cut_and_the_rest_can_be_paged_without_a_scan(tmp_path):
    server = build_server(_repo(tmp_path, 400))
    text, first = _call(server, "aletheore_decisions", {"target": "app.py"})
    assert len(text) <= 20_000
    assert first["_budget"]["truncated"]["decisions"]["total"] == 400
    assert "aletheore_page" in first["_budget"]["how_to_get_more"]

    seen, offset = [], 0
    while offset is not None:
        _, page = _call(server, "aletheore_page", {
            "tool": "aletheore_decisions", "target": "app.py", "section": "decisions", "offset": offset})
        seen += [d["evidence"] for d in page["items"]]
        offset = page["next_offset"]
    assert seen == [f"app.py:{i}" for i in range(1, 401)]


def test_a_small_report_is_unchanged(tmp_path):
    _, result = _call(build_server(_repo(tmp_path, 2)), "aletheore_decisions", {"target": "app.py"})
    assert "_budget" not in result and len(result["decisions"]) == 2


def test_paging_an_outside_path_is_an_error(tmp_path):
    server = build_server(_repo(tmp_path, 1))
    try:
        text, _ = _call(server, "aletheore_page", {
            "tool": "aletheore_decisions", "target": "../x", "section": "decisions"})
    except Exception as exc:  # call_tool raises for a flagged failure in some mcp releases
        text = str(exc)
    assert "outside the repository" in text
