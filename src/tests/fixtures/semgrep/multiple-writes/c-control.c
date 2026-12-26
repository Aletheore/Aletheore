void handleUpdate(Request *request) { transaction_begin(); db.insert(first); db.update(second); transaction_commit();
}
