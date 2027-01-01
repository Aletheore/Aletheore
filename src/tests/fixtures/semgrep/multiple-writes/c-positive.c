// ruleid-next-line: multiple-writes-without-transaction
void handleUpdate(Request *request) { db.insert(first); db.update(second);
}
