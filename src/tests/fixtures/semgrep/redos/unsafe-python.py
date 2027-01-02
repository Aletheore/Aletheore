import re


def handler(request):
    value = request.args.get("value", "")
    re.search(r"(a+)+$", value)  # ruleid: python-regex-redos-taint-hint
    return re.search(r"((a|b)+)+$", value)  # ruleid: python-regex-redos-taint-hint
