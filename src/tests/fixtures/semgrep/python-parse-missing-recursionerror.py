import json


def vulnerable(raw):
    try:  # ruleid: python-parse-missing-recursionerror
        value = json.loads(raw)
        return walk(value)
    except (ValueError, TypeError):
        return None


def handles_recursive_input(raw):
    try:  # ok: python-parse-missing-recursionerror
        value = json.loads(raw)
        return walk(value)
    except (ValueError, TypeError, RecursionError):
        return None
