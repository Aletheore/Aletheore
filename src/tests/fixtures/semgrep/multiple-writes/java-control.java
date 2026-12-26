public void handleUpdate(Request request) { transaction(() -> { db.insert(first); db.update(second); });
}
