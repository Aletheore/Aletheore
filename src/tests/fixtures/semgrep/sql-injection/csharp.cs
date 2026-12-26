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
var commandText = "SELECT * FROM accounts WHERE name = '" + Request.Query["name"] + "'";
var command = new SqlCommand();
// ruleid-next-line: sql-injection-csharp-hint
command.CommandText = commandText;
var safeCommand = new SqlCommand("SELECT * FROM accounts WHERE name = @name", connection);
// ok: sql-injection-csharp-hint
safeCommand.Parameters.AddWithValue("@name", Request.Query["name"]);
var dapperSql = "SELECT * FROM accounts WHERE name = '" + Request.Query["name"] + "'";
// ruleid-next-line: sql-injection-csharp-hint
connection.Query(dapperSql);
// ok: sql-injection-csharp-hint
connection.Query("SELECT * FROM accounts WHERE name = @name", new { name = Request.Query["name"] });
// ok: sql-injection-csharp-hint
db.Database.ExecuteSqlRaw("SELECT * FROM accounts WHERE name = {0}", Request.Query["name"]);
var safeId = int.Parse(Request.Query["id"]);
// ok: sql-injection-csharp-hint
db.FromSqlRaw("SELECT * FROM accounts WHERE id = " + safeId);
