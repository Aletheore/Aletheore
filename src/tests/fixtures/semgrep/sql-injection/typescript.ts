// ruleid-next-line: sql-injection-typescript-hint
db.execute("SELECT * FROM accounts WHERE name = '" + req.query.name + "'");
// ok: sql-injection-typescript-hint
db.execute("SELECT * FROM accounts WHERE name = ?", [req.query.name]);
const name = req.params.name;
const sql = `SELECT * FROM accounts WHERE name = '${name}'`;
// ruleid-next-line: sql-injection-typescript-hint
db.query(sql);
const rawQuery = `SELECT * FROM accounts WHERE name = '${req.body.name}'`;
// ruleid-next-line: sql-injection-typescript-hint
sequelize.query(rawQuery);
const bracketQuery = `SELECT * FROM accounts WHERE name = '${req.body['name']}'`;
// ruleid-next-line: sql-injection-typescript-hint
db.raw(bracketQuery);

async function koaQuery(ctx: KoaContext, db: Db) {
  const query = "SELECT * FROM users WHERE name = '" + ctx.params.name + "'";
  // ruleid-next-line: sql-injection-typescript-hint
  await db.query(query);
  // ok: sql-injection-typescript-hint
  await db.query("SELECT * FROM users WHERE name = ?", ["fixed"]);
}
const safeId = Number(req.query.id);
const safeQuery = `SELECT * FROM accounts WHERE id = ${safeId}`;
// ok: sql-injection-typescript-hint
db.query(safeQuery);
