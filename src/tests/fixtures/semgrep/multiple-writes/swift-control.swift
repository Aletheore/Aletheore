func handleUpdate(_ request: Request) { db.transaction { db.insert(first); db.update(second) }
}
