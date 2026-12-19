def handle_update(request): return db.transaction(lambda: (db.insert(first), db.update(second)))
# This doc text mentions writes but does not execute them:
"""create() may insert a record and then update() or remove() related rows."""
