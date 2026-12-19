def read_path(path):
    try:
        with open(path) as stream:  # ok: python-toctou-path-hint
            return stream.read()
    except FileNotFoundError:
        return None
