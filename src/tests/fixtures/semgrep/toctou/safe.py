def read_path(path):
    try:
        with open(path) as stream:
            return stream.read()
    except FileNotFoundError:
        return None
