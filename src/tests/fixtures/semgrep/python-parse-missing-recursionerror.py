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


def vulnerable_toml_load(stream):
    try:  # ruleid: python-parse-missing-recursionerror
        value = toml.load(stream)
        return walk(value)
    except toml.TomlDecodeError:
        return None


def vulnerable_yaml_full_load(raw):
    try:  # ruleid: python-parse-missing-recursionerror
        value = yaml.full_load(raw)
        return walk(value)
    except (ValueError, TypeError):
        return None


def catches_only_json_syntax_errors(raw):
    try:  # ruleid: python-parse-missing-recursionerror
        value = json.loads(raw)
        return value
    except json.JSONDecodeError:
        return None


def catches_only_yaml_errors(raw):
    try:  # ruleid: python-parse-missing-recursionerror
        value = yaml.safe_load(raw)
        return value
    except yaml.YAMLError:
        return None


def catches_all_errors(raw):
    try:  # ok: python-parse-missing-recursionerror
        value = json.loads(raw)
        return value
    except Exception:
        return None


def catches_all_errors_with_alias(raw):
    try:  # ok: python-parse-missing-recursionerror
        value = json.loads(raw)
        return value
    except Exception as error:
        return None


def catches_base_exceptions_in_tuple(raw):
    try:  # ok: python-parse-missing-recursionerror
        value = json.loads(raw)
        return value
    except (TypeError, BaseException):
        return None
