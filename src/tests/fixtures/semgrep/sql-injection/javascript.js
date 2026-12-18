// ruleid-next-line: sql-injection-javascript-hint
db.query("SELECT * FROM accounts WHERE name = '" + req.query.name + "'");
// ok: sql-injection-javascript-hint
db.query("SELECT * FROM accounts WHERE name = ?", [req.query.name]);
const name = req.params.name;
const sql = `SELECT * FROM accounts WHERE name = '${name}'`;
// ruleid-next-line: sql-injection-javascript-hint
db.execute(sql);
