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


def vulnerable_file_load(stream):
    try:  # ruleid: python-parse-missing-recursionerror
        value = json.load(stream)
        return walk(value)
    except (ValueError, TypeError):
        return None


def vulnerable_tomli_load(stream):
    try:  # ruleid: python-parse-missing-recursionerror
        value = tomli.load(stream)
        return walk(value)
    except (ValueError, TypeError):
        return None


def vulnerable_yaml_full_load(raw):
    try:  # ruleid: python-parse-missing-recursionerror
        value = yaml.full_load(raw)
        return walk(value)
    except (ValueError, TypeError):
        return None
