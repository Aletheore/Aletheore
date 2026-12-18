// ruleid-next-line: sql-injection-go-hint
db.Query("SELECT * FROM accounts WHERE name = '" + r.URL.Query().Get("name") + "'")
// ok: sql-injection-go-hint
db.Query("SELECT * FROM accounts WHERE name = ?", r.URL.Query().Get("name"))
name := r.FormValue("name")
query := "SELECT * FROM accounts WHERE name = '" + name + "'"
// ruleid-next-line: sql-injection-go-hint
db.Exec(query)
