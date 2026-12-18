def handle_update(request): return db.transaction(lambda: (db.insert(first), db.update(second)))
