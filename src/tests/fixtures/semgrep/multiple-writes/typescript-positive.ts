// ruleid-next-line: multiple-writes-without-transaction
async function handleUpdate(request: Request) { db.insert(first); db.update(second);
}
