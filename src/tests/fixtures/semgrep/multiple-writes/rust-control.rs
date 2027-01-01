fn handle_update(request: Request) { db.transaction(|| { db.insert(first); db.update(second); });
}
