def find_matches(candidates, existing_values):
    existing_values: list[str]
    matches = []
    for candidate in candidates:
        if candidate in existing_values:  # ruleid: python-linear-membership-in-loop
            matches.append(candidate)

    constant_lookup = ("a", "b")
    for candidate in candidates:
        if candidate in constant_lookup:  # ok: constant-sized tuple lookup
            matches.append(candidate)

    set_lookup = {"a", "b"}
    for candidate in candidates:
        if candidate in set_lookup:  # ok: constant-time set membership
            matches.append(candidate)
