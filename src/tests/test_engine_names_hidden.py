import re

from aletheore import cli, mcp_server

ENGINES = re.compile(r"bearer|semgrep|trivy|joern|gosec|bandit|sonarqube|\bpmd\b|checkov", re.I)


def test_the_interactive_scan_prompt_does_not_name_an_engine(monkeypatch):
    asked = []
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli, "_confirm", lambda text, *a, **k: asked.append(text) or False)
    cli._resolve_bearer_toggle(None)
    assert asked and not ENGINES.search(asked[0]), asked


def test_mcp_tool_descriptions_do_not_name_an_engine():
    for name, description in mcp_server._QUERY_TOOL_DESCRIPTIONS.items():
        assert not ENGINES.search(description), (name, description)
