import re


def handler(request):
    value = request.args.get("value", "")
    return re.search(r"(a+)+$", value)  # ruleid: python-regex-redos-taint-hint
