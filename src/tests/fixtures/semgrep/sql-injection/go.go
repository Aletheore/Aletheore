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
queryContext := "SELECT * FROM accounts WHERE name = '" + r.URL.Query().Get("name") + "'"
// ruleid-next-line: sql-injection-go-hint
db.QueryContext(ctx, queryContext)
execContext := "UPDATE accounts SET name = '" + c.Query("name") + "'"
// ruleid-next-line: sql-injection-go-hint
db.ExecContext(ctx, execContext)
// ok: sql-injection-go-hint
db.QueryContext(ctx, "SELECT * FROM accounts WHERE name = ?", r.URL.Query().Get("name"))
// ok: sql-injection-go-hint
db.ExecContext(ctx, "UPDATE accounts SET name = ?", c.Query("name"))
dynamicGinQuery := "SELECT * FROM accounts WHERE name = '" + c.DefaultQuery("name", "") + "'"
// ruleid-next-line: sql-injection-go-hint
db.Query(dynamicGinQuery)
// ok: sql-injection-go-hint
db.Query("SELECT * FROM accounts WHERE name = ?", c.PostForm("name"))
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
