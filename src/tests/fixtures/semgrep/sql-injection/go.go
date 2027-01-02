// ruleid-next-line: sql-injection-go-hint
db.Query("SELECT * FROM accounts WHERE name = '" + r.URL.Query().Get("name") + "'")
// ok: sql-injection-go-hint
db.Query("SELECT * FROM accounts WHERE name = ?", r.URL.Query().Get("name"))
name := r.FormValue("name")
query := "SELECT * FROM accounts WHERE name = '" + name + "'"
// ruleid-next-line: sql-injection-go-hint
db.Exec(query)
queryRow := "SELECT * FROM accounts WHERE name = '" + r.PostFormValue("name") + "'"
// ruleid-next-line: sql-injection-go-hint
db.QueryRow(queryRow)
// ok: sql-injection-go-hint
db.QueryRow("SELECT * FROM accounts WHERE name = ?", r.FormValue("name"))
queryContext := "SELECT * FROM accounts WHERE name = '" + r.URL.Query().Get("name") + "'"
// ruleid-next-line: sql-injection-go-hint
db.QueryContext(ctx, queryContext)
// ok: sql-injection-go-hint
db.QueryContext(ctx, "SELECT * FROM accounts WHERE name = ?", r.URL.Query().Get("name"))
// ok: sql-injection-go-hint
db.Prepare("SELECT * FROM accounts WHERE name = ?")
queryRowContext := "SELECT * FROM accounts WHERE name = '" + r.PostFormValue("name") + "'"
// ruleid-next-line: sql-injection-go-hint
db.QueryRowContext(ctx, queryRowContext)
// ok: sql-injection-go-hint
db.QueryRowContext(ctx, "SELECT * FROM accounts WHERE name = ?", r.PostFormValue("name"))
prepareContext := "SELECT * FROM accounts WHERE name = '" + r.FormValue("name") + "'"
// ruleid-next-line: sql-injection-go-hint
db.PrepareContext(ctx, prepareContext)
// ok: sql-injection-go-hint
db.PrepareContext(ctx, "SELECT * FROM accounts WHERE name = ?")
