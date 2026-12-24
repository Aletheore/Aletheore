"""`find_blast_radius` with a symbol: the functions that reach it through resolved calls, not only files that import it."""
import json

import pytest
from typer.testing import CliRunner

from aletheore.cli import app
from aletheore.code_graph.source import evidence_on_index
from aletheore.query import find_blast_radius

FILES = {
    "pricing.py": "def total(x):\n    return x\n\ndef unused():\n    return 0\n",
    "checkout.py": "from pricing import total\n\ndef checkout():\n    return total(1)\n",
    "receipt.py": "from checkout import checkout\n\ndef receipt():\n    return checkout()\n",
    "banner.py": "import pricing\n\ndef banner():\n    return 'total'\n",
}


@pytest.fixture(scope="module")
def scanned(tmp_path_factory):
    repo = tmp_path_factory.mktemp("repo")
    for name, text in FILES.items():
        (repo / name).write_text(text)
    result = CliRunner().invoke(app, ["scan", str(repo), "--no-check-vulnerabilities", "--no-check-licenses",
                                      "--no-check-static-analysis", "--no-scan-git-history"])
    assert result.exit_code == 0, result.output
    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    return repo, evidence_on_index(evidence, repo, calls=True)


def _callers(scanned, symbol):
    repo, evidence = scanned
    return find_blast_radius(evidence, repo, "pricing.py", symbol)["symbol_callers"]


def test_callers_are_followed_beyond_direct_importers(scanned):
    data = _callers(scanned, "total")
    assert data["available"] is True
    assert [(c["file"], c["symbol"], c["depth"]) for c in data["callers"]] == [("checkout.py", "checkout", 1), ("receipt.py", "receipt", 2)]
    assert data["total_found"] == 2 and data["callers"][0]["confidence"] in ("exact", "resolved", "inferred")


def test_no_caller_says_what_that_does_not_prove(scanned):
    data = _callers(scanned, "unused")
    assert data["callers"] == [] and "not proof" in data["note"]


def test_a_name_the_scan_does_not_know_is_not_an_empty_answer(scanned):
    data = _callers(scanned, "nope")
    assert data["available"] is False and "nope" in data["reason"]


def test_without_a_call_graph_it_says_so(scanned):
    repo, evidence = scanned
    bare = {**evidence, "repository": {k: v for k, v in evidence["repository"].items() if k != "call_graph"}}
    data = find_blast_radius(bare, repo, "pricing.py", "total")["symbol_callers"]
    assert data["available"] is False and "call graph" in data["reason"]


def test_without_a_symbol_the_answer_is_as_before(scanned):
    repo, evidence = scanned
    assert "symbol_callers" not in find_blast_radius(evidence, repo, "pricing.py")


def test_a_path_written_another_way_finds_the_same_callers(scanned):
    repo, evidence = scanned
    data = find_blast_radius(evidence, repo, "./pricing.py", "total")["symbol_callers"]
    assert data["available"] is True and data["total_found"] == 2
