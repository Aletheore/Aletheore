// ruleid-next-line: multiple-writes-without-transaction
fun handleUpdate(request: Request) { db.insert(first); db.update(second)
}
