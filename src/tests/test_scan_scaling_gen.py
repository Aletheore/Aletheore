import importlib.util
import random
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location("scan_scaling_gen", Path(__file__).resolve().parents[2] / "benchmarks" / "scan-scaling" / "gen.py")
gen = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gen)


def test_too_few_modules_raises_instead_of_looping_forever():
    with pytest.raises(ValueError):
        gen._targets(random.Random(1), 2, 0)


def test_three_modules_give_eight_distinct_targets():
    assert len(set(gen._targets(random.Random(1), 3, 0))) == gen.IMPORTS
