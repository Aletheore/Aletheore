from functools import cache, lru_cache
import functools


@lru_cache(maxsize=None)  # ruleid: python-unbounded-lru-cache
def unbounded(value):
    return value


@functools.lru_cache(maxsize=128)  # ok: python-unbounded-lru-cache
def bounded(value):
    return value


@cache  # ruleid: python-unbounded-lru-cache
def also_unbounded(value):
    return value
