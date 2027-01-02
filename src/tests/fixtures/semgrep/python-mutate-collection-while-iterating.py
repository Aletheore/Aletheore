for key in mapping:  # ruleid: python-mutate-collection-while-iterating
    if should_remove(key):
        del mapping[key]

for key in mapping:  # ruleid: python-mutate-collection-while-iterating
    mapping[make_key(key)] = transform(mapping[key])

for key in mapping:  # ruleid: python-mutate-collection-while-iterating
    mapping.update(make_updates(key))

for item in values:  # ruleid: python-mutate-collection-while-iterating
    values.add(transform(item))

for item in values:  # ruleid: python-mutate-collection-while-iterating
    values.discard(item)

for key in mapping.copy():
    del mapping[key]

for item in values.copy():
    values.add(transform(item))
