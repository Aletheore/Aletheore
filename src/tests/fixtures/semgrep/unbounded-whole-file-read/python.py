from pathlib import Path

payload = Path(upload_path).read_bytes()  # ruleid: python-repository-file-read-without-visible-size-cap
payload = open(upload_path).read(4096)  # ok: python-repository-file-read-without-visible-size-cap
