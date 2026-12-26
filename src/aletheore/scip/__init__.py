"""SCIP (sourcegraph/scip) index support: read an index and turn it into exact call edges."""
from .reader import ScipError, ScipIndex, read_index, read_index_bytes

__all__ = ["ScipError", "ScipIndex", "read_index", "read_index_bytes"]
