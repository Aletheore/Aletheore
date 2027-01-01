import os
from pathlib import Path

def read_path(path):
    if os.path.exists(path):  # ruleid: python-toctou-path-hint
        return open(path).read()

def read_pathlib(path):
    candidate = Path(path)
    if candidate.exists():  # ruleid: python-toctou-path-hint
        return candidate.read_text()

def read_regular_file(path):
    candidate = Path(path)
    if candidate.is_file():  # ruleid: python-toctou-path-hint
        return candidate.open().read()

def read_path_with_builtin_open(path):
    candidate = Path(path)
    if candidate.exists():  # ruleid: python-toctou-path-hint
        return open(candidate).read()

def read_after_isfile(path):
    if os.path.isfile(path):  # ruleid: python-toctou-path-hint
        return open(path).read()

def read_after_isdir(path):
    if os.path.isdir(path):  # ruleid: python-toctou-path-hint
        return open(path).read()

def read_after_lexists(path):
    if os.path.lexists(path):  # ruleid: python-toctou-path-hint
        return open(path).read()

def read_after_access(path):
    if os.access(path, os.R_OK):  # ruleid: python-toctou-path-hint
        return open(path).read()
