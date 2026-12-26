"""A limit on the work one file may cause. Reading nested or unclosed text can take time that grows with the square of its size, and a
scan reads files nobody has checked. Counting characters gives the same result on every machine, which a clock would not."""
from __future__ import annotations

import threading


class TooMuchWork(Exception):
    """The file is given up on; the caller records it as failed."""


_state = threading.local()
_STEP = 12        # what one search costs besides the characters it passes


def allow(size: int, each: int = 15, base: int = 500_000) -> None:
    """Start counting for a file of `size` bytes. Of the files in 26 repositories, the one that came
    closest used a third of this."""
    _state.left = size * each + base


def spend(characters: int) -> None:
    characters += _STEP
    left = getattr(_state, "left", None)
    if left is not None:
        _state.left = left - characters
        if left < characters:
            raise TooMuchWork
