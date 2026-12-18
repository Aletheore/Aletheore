import os

def read_path(path):
    if os.path.exists(path):  # ruleid: python-toctou-path-hint
        return open(path).read()
