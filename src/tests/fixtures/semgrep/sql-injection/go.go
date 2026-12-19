// ruleid-next-line: sql-injection-go-hint
db.Query("SELECT * FROM accounts WHERE name = '" + r.URL.Query().Get("name") + "'")
// ruleid-next-line: sql-injection-go-hint
db.Query("SELECT * FROM accounts WHERE name = '" + c.Query("name") + "'")
// ok: sql-injection-go-hint
db.Query("SELECT * FROM accounts WHERE name = ?", r.URL.Query().Get("name"))
// ok: sql-injection-go-hint
db.Query("SELECT * FROM accounts WHERE name = ?", c.Query("name"))
name := r.FormValue("name")
query := "SELECT * FROM accounts WHERE name = '" + name + "'"
// ruleid-next-line: sql-injection-go-hint
db.Exec(query)
queryRow := "SELECT * FROM accounts WHERE name = '" + r.PostFormValue("name") + "'"
// ruleid-next-line: sql-injection-go-hint
db.QueryRow(queryRow)
// ok: sql-injection-go-hint
db.QueryRow("SELECT * FROM accounts WHERE name = ?", r.FormValue("name"))
