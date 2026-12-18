import yaml


def parse_untrusted(data):
    return yaml.safe_load(data)  # ruleid: python-yaml-alias-bomb
