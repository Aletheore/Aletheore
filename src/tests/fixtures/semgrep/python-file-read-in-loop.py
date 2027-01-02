from pathlib import Path

for match in matches:
    content = Path(match.path).read_text(encoding="utf-8")  # ruleid: python-file-read-in-loop

content = Path(path).read_text(encoding="utf-8")
for match in matches:
    process(content, match)
