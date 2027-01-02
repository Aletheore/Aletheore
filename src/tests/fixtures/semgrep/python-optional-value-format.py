from typing import Optional

def unsafe(value: Optional[float]) -> str:
    return f"{value:.3f}"  # ruleid: python-optional-value-format

def unsafe_union(value: float | None) -> str:
    return f"{value:.3f}"  # ruleid: python-optional-value-format

def guarded(value: Optional[float]) -> str:
    if value is not None:
        return f"{value:.3f}"
    return "n/a"

def non_optional(value: float) -> str:
    return f"{value:.3f}"
