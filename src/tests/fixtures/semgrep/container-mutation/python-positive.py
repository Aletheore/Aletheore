def remove_keys(mapping, doomed):
    for key in mapping:
        mapping.pop(key)  # ruleid: python-container-structurally-mutated-during-iteration


def add_set_values(values):
    for value in values:
        values.add(value + 1)  # ruleid: python-container-structurally-mutated-during-iteration


def add_mapping_entry(mapping, new_entries):
    for key in mapping:
        mapping.update(new_entries)  # ruleid: python-container-structurally-mutated-during-iteration


def delete_mapping_entry(mapping):
    for key in mapping:
        del mapping[key]  # ruleid: python-container-structurally-mutated-during-iteration


def mutate_values_only(mapping):
    for key in mapping:
        mapping[key] = mapping[key] + 1  # ok: python-container-structurally-mutated-during-iteration


def mutate_another_mapping(mapping, expired):
    for key in mapping:
        expired.pop(key, None)  # ok: python-container-structurally-mutated-during-iteration


def remove_from_snapshot(mapping):
    for key in list(mapping):
        mapping.pop(key)  # ok: python-container-structurally-mutated-during-iteration
