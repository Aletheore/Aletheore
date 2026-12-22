from pathlib import Path

path = Path("input.txt")
text = path.read_text()  # ruleid: python-text-read-no-encoding
text = path.read_text(encoding="utf-8")
literal = Path("literal.txt").read_text()  # ok: python-text-read-no-encoding
binary = open("input.bin", "rb").read()
