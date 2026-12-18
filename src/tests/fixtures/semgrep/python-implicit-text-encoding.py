from pathlib import Path


def implicit(path):
    return Path(path).read_text()  # ruleid: python-implicit-text-encoding


def explicit(path):
    return Path(path).read_text(encoding="utf-8")  # ok: python-implicit-text-encoding


def binary(path):
    return open(path, "rb")  # ok: python-implicit-text-encoding
