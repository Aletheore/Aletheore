def remove_obsolete(values):
    for item in values:
        if item.startswith("obsolete_"):
            values.remove(item)  # ruleid: python-mutate-set-while-iterating


def discard_obsolete(values):
    for item in values:
        if item.startswith("obsolete_"):
            values.discard(item)  # ruleid: python-mutate-set-while-iterating


def pop_one(values):
    for item in values:
        values.pop()  # ruleid: python-mutate-set-while-iterating


def clear_values(values):
    for item in values:
        values.clear()  # ruleid: python-mutate-set-while-iterating


def remove_from_snapshot(values):
    for item in list(values):
        values.discard(item)


def remove_from_aliased_set(values):
    iterated = values
    for item in iterated:
        values.remove(item)  # ruleid: python-mutate-set-while-iterating
