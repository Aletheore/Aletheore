// ruleid-next-line: multiple-writes-without-transaction
function handleUpdate($request) { $db->insert($first); $db->update($second);
}
