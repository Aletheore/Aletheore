func handleUpdate(w http.ResponseWriter, r *http.Request) { tx, _ := db.BeginTx(r.Context(), nil); tx.Insert(first); tx.Update(second); tx.Commit()
}
