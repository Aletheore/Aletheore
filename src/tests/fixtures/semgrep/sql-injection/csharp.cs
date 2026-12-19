// ruleid-next-line: sql-injection-csharp-hint
db.FromSqlRaw("SELECT * FROM accounts WHERE name = '" + Request.Query["name"] + "'");
// ok: sql-injection-csharp-hint
db.FromSqlRaw("SELECT * FROM accounts WHERE name = @name", new { name = Request.Query["name"] });
var name = Request.Form["name"];
var sql = "SELECT * FROM accounts WHERE name = '" + name + "'";
// ruleid-next-line: sql-injection-csharp-hint
new SqlCommand(sql, connection);
var rawSql = "SELECT * FROM accounts WHERE name = '" + Request.Query["name"] + "'";
// ruleid-next-line: sql-injection-csharp-hint
db.ExecuteSqlRaw(rawSql);
// ruleid-next-line: sql-injection-csharp-hint
db.Database.ExecuteSqlRaw(rawSql);
// ok: sql-injection-csharp-hint
db.Database.ExecuteSqlRaw("SELECT * FROM accounts WHERE name = {0}", Request.Query["name"]);
var safeId = int.Parse(Request.Query["id"]);
// ok: sql-injection-csharp-hint
db.FromSqlRaw("SELECT * FROM accounts WHERE id = " + safeId);
