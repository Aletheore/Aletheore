def load_bounded_stream(path, max_bytes):
    with path.open("rb") as source:
        return source.read(max_bytes + 1)
