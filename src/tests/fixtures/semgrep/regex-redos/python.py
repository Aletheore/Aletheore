import re

pattern = re.compile(r"(a+)+$")  # ruleid: regex-catastrophic-backtracking
safe = re.compile(r"a+$")  # ok: regex-catastrophic-backtracking
safe_disjoint_alternatives = re.compile(r"(cat|dog)+$")  # ok: regex-catastrophic-backtracking
