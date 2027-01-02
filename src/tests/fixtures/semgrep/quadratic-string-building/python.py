def join_lines(lines):
    result: str = ""
    for line in lines:
        result += line  # ruleid: python-quadratic-string-building
    return result

parts = []
for line in lines:
    parts.append(line)
result = "".join(parts)

def count_items(items):
    result = 0
    for item in items:
        result += 1  # ok: numeric accumulation is not string building
    return result
