import re


def compile_per_item(patterns):
    for pattern in patterns:
        re.compile(pattern)  # ruleid: python-regex-compile-in-loop


def reuse_compiled(patterns):
    compiled = re.compile("fixed")
    for value in patterns:  # ok: python-regex-compile-in-loop
        compiled.search(value)
