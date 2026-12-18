async function handleUpdate(request: Request) { await db.transaction(async tx => { tx.insert(first); tx.update(second); });
}
