// ruleid-next-line: sql-injection-typescript-hint
db.execute("SELECT * FROM accounts WHERE name = '" + req.query.name + "'");
// ok: sql-injection-typescript-hint
db.execute("SELECT * FROM accounts WHERE name = ?", [req.query.name]);
const name = req.params.name;
const sql = `SELECT * FROM accounts WHERE name = '${name}'`;
// ruleid-next-line: sql-injection-typescript-hint
db.query(sql);
