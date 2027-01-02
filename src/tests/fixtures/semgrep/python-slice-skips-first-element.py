def contains_candidate(values, candidate):
    first = values[0]
    return candidate in values[1:]  # ruleid: python-slice-skips-first-element


def scans_all(values, candidate):
    return candidate in values[:]
