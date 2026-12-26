callbacks = []
for item in items:
    callbacks.append(lambda: item)  # ruleid: python-loop-variable-closure-capture

callbacks = [lambda item=item: item for item in items]
