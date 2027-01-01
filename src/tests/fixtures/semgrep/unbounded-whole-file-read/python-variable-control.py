def load_repository_file(path, max_bytes):
    size = path.stat().st_size
    if size > max_bytes:
        raise ValueError("input too large")
    payload = path.read_bytes()
    return payload
