from pathlib import Path


def read_config(path):
    handle = Path(path).open()  # ruleid: python-resource-not-closed
    return handle.read()
