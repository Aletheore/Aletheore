def process(values, rows):
    for row in rows:
        values.sort()  # ruleid: python-sort-inside-loop
    values.sort()
