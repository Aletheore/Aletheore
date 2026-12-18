import re
from pathlib import Path

QUERY = Path(__file__).parent.parent / "aletheore" / "static_analysis" / "joern_queries" / "go_taint_paths.sc"


def test_every_interpolated_json_string_in_the_taint_query_closes_once():
    """A real Joern run is not part of CI. An unescaped quote inside `s"..."` ends the string early and the whole
    query fails to compile, which is how `\\"nodes":[` shipped in 0.18.0."""
    for number, line in enumerate(QUERY.read_text().splitlines(), 1):
        start = re.search(r'(?<![A-Za-z0-9_])s"', line)   # an interpolated string, not the end of a word like Values"
        if start is None or line.lstrip().startswith("//"):
            continue
        body = line[start.end():]
        interpolations = re.sub(r"\$\{[^}]*\}", "", body)
        assert len(re.findall(r'(?<!\\)"', interpolations)) == 1, f"line {number}: unescaped quote inside the string"
