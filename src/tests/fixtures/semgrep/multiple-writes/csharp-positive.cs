// ruleid-next-line: multiple-writes-without-transaction
public void handleUpdate(Request request) { db.Insert(first); db.Update(second);
}
