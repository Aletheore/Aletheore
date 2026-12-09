"""Symlinks in tests.

Windows lets an account create symlinks only with Developer Mode or admin
rights; without them os.symlink raises OSError with winerror 1314
(ERROR_PRIVILEGE_NOT_HELD). A test that needs a symlink is skipped then,
not failed. Any other error still fails the test.
"""

import os
from pathlib import Path

import pytest

_ERROR_PRIVILEGE_NOT_HELD = 1314


def symlink_or_skip(link: Path, target: Path, target_is_directory: bool = False) -> None:
    try:
        os.symlink(target, link, target_is_directory=target_is_directory)
    except OSError as exc:
        if getattr(exc, "winerror", None) == _ERROR_PRIVILEGE_NOT_HELD:
            pytest.skip("this account cannot create symlinks (Windows needs Developer Mode or admin rights)")
        raise
