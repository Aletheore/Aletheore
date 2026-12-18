import pathlib
import posixpath
from pathlib import Path


def unnormalized(rel, reference):
    key = (Path(rel).parent / reference).as_posix()  # ruleid: python-relative-path-not-normalized
    return key


def normalized(rel, reference):
    key = posixpath.normpath((Path(rel).parent / reference).as_posix())  # ok: python-relative-path-not-normalized
    return key


def qualified_path(rel, reference):
    key = (pathlib.Path(rel).parent / reference).as_posix()  # ruleid: python-relative-path-not-normalized
    return key
