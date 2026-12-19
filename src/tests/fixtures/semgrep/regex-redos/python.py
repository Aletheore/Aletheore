import re

pattern = re.compile(r"(a+)+$")  # ruleid: regex-catastrophic-backtracking
safe = re.compile(r"a+$")  # ok: regex-catastrophic-backtracking
