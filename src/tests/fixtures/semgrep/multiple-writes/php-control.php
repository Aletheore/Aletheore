function handleUpdate($request) { $db->transaction(function () { $db->insert($first); $db->update($second); });
}
