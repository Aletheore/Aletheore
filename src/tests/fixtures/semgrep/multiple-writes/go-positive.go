// ruleid-next-line: multiple-writes-without-transaction
func handleUpdate(w http.ResponseWriter, r *http.Request) { db.Insert(first); db.Update(second)
}
