function handleUpdate(request) { db.transaction(() => { db.insert(first); db.update(second); });
}
