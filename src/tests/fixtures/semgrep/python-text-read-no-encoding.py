from pathlib import Path

path = Path("input.txt")
text = path.read_text()  # ruleid: python-text-read-no-encoding
text = path.read_text(encoding="utf-8")
literal = Path("literal.txt").read_text()  # ruleid: python-implicit-text-encoding # ok: python-text-read-no-encoding
attribute = self.path.read_text()  # ruleid: python-text-read-no-encoding # ok: python-implicit-text-encoding
attribute = config.file.read_text()  # ruleid: python-text-read-no-encoding # ok: python-implicit-text-encoding
subscript = paths[0].read_text()  # ruleid: python-text-read-no-encoding # ok: python-implicit-text-encoding
call = get_path().read_text()  # ruleid: python-text-read-no-encoding # ok: python-implicit-text-encoding
safe_attribute = self.path.read_text(encoding="utf-8")  # ok: python-text-read-no-encoding # ok: python-implicit-text-encoding
binary = open("input.bin", "rb").read()
