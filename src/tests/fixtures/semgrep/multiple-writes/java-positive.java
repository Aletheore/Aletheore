// ruleid-next-line: multiple-writes-without-transaction
public void handleUpdate(Request request) { db.insert(first); db.update(second);
}
