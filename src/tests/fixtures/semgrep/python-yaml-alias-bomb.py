import yaml
from flask import request


TRUSTED_CONFIG = "name: scanner"


def parse_untrusted_request():
    return yaml.safe_load(request.get_data(as_text=True))  # ruleid: python-yaml-alias-bomb


def parse_django_body(request):
    return yaml.safe_load(request.body)  # ruleid: python-yaml-alias-bomb


async def parse_fastapi_body(request):
    return yaml.safe_load(await request.body())  # ruleid: python-yaml-alias-bomb


def parse_trusted_config():
    return yaml.safe_load(TRUSTED_CONFIG)  # ok: python-yaml-alias-bomb
