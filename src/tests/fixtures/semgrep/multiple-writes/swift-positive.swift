// ruleid-next-line: multiple-writes-without-transaction
func handleUpdate(_ request: Request) { db.insert(first); db.update(second)
}
