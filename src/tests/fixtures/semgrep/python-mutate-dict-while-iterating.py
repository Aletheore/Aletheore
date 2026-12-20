def add_missing(mapping):
    for key in mapping:
        if key.startswith("legacy_"):
            mapping[key.removeprefix("legacy_")] = mapping[key]


def delete_obsolete(mapping):
    for key in mapping:
        if key.startswith("obsolete_"):
            del mapping[key]  # ruleid: python-mutate-dict-while-iterating


def pop_obsolete(mapping):
    for key in mapping:
        if key.startswith("obsolete_"):
            mapping.pop(key)  # ruleid: python-mutate-dict-while-iterating


def clear_mapping(mapping):
    for key in mapping:
        mapping.clear()  # ruleid: python-mutate-dict-while-iterating


def update_after_snapshot(mapping):
    additions = {}
    for key in list(mapping):
        if key.startswith("legacy_"):
            additions[key.removeprefix("legacy_")] = mapping[key]
    mapping.update(additions)


def mutate_values_only(mapping):
    for key in mapping:
        mapping[key] = str(mapping[key])
