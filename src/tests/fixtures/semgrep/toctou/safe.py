from pathlib import Path

def read_path(path):
    try:
        with open(path) as stream:  # ok: python-toctou-path-hint
            return stream.read()
    except FileNotFoundError:
        return None

def read_pathlib(path):
    try:
        return Path(path).read_text()
    except FileNotFoundError:
        return None
