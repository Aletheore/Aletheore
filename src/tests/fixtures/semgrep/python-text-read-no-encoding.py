from pathlib import Path

text = open("input.txt").read()  # ruleid: python-text-read-no-encoding
text = open("input.txt", "r", encoding="utf-8").read()
text = Path("input.txt").read_text()  # ruleid: python-text-read-no-encoding
text = Path("input.txt").read_text(encoding="utf-8")
binary = open("input.bin", "rb").read()
