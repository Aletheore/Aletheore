"""A workspace folder for the extension-host harness: one importable module.

The host only needs a folder to open; activation spawns no CLI, so this file is
never scanned or analysed by the measurement.
"""


def greet(name: str) -> str:
    """Return a greeting, so the fixture has something `tests-for` could find."""
    return f"hello {name}"
