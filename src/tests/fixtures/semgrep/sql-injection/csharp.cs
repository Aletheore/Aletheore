// ruleid-next-line: sql-injection-csharp-hint
db.FromSqlRaw("SELECT * FROM accounts WHERE name = '" + Request.Query["name"] + "'");
// ok: sql-injection-csharp-hint
db.FromSqlRaw("SELECT * FROM accounts WHERE name = @name", new { name = Request.Query["name"] });
var name = Request.Form["name"];
var sql = "SELECT * FROM accounts WHERE name = '" + name + "'";
// ruleid-next-line: sql-injection-csharp-hint
new SqlCommand(sql, connection);
