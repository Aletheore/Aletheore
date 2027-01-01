from pathlib import Path


def read_config(path):
    handle = Path(path).open()
    try:
        return handle.read()
    finally:
        handle.close()
