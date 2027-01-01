import re


def handler(request):
    value = request.args.get("value", "")
    return re.search(r"^[a-z0-9]+$", value)  # ok: python-regex-redos-taint-hint
