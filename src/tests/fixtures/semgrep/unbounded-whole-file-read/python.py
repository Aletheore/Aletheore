from pathlib import Path

payload = Path(upload_path).read_bytes()  # ruleid: unbounded-whole-file-read
