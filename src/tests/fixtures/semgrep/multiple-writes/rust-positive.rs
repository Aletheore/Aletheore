// ruleid-next-line: multiple-writes-without-transaction
fn handle_update(request: Request) { db.insert(first); db.update(second);
}
