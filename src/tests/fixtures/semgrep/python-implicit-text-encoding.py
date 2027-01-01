from pathlib import Path


def implicit(path):
    return Path(path).read_text()  # ruleid: python-implicit-text-encoding


def explicit(path):
    return Path(path).read_text(encoding="utf-8")  # ok: python-implicit-text-encoding


def binary(path):
    return open(path, "rb")  # ok: python-implicit-text-encoding


def open_default_text(path):
    return open(path)  # ruleid: python-implicit-text-encoding


def io_default_text(path):
    return io.open(path, "r")  # ruleid: python-implicit-text-encoding


def path_open_default(path):
    return Path(path).open()  # ruleid: python-implicit-text-encoding


def builtins_open_explicit(path):
    return builtins.open(path, encoding="utf-8")  # ok: python-implicit-text-encoding


def open_binary_explicit(path):
    return open(path, "rb")  # ok: python-implicit-text-encoding


def open_text_with_newline(path):
    return open(path, "w", newline="")  # ruleid: python-implicit-text-encoding


def open_text_with_newline_and_encoding(path):
    return open(path, "w", encoding="utf-8", newline="")  # ok: python-implicit-text-encoding
