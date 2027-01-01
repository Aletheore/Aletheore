// ruleid-next-line: sql-injection-javascript-hint
db.query("SELECT * FROM accounts WHERE name = '" + req.query.name + "'");
// ok: sql-injection-javascript-hint
db.query("SELECT * FROM accounts WHERE name = ?", [req.query.name]);
const name = req.params.name;
const sql = `SELECT * FROM accounts WHERE name = '${name}'`;
// ruleid-next-line: sql-injection-javascript-hint
db.execute(sql);
const rawQuery = `SELECT * FROM accounts WHERE name = '${req.query['name']}'`;
// ruleid-next-line: sql-injection-javascript-hint
knex.raw(rawQuery);

async function koaQuery(ctx, db) {
  const query = "SELECT * FROM users WHERE name = '" + ctx.query.name + "'";
  // ruleid-next-line: sql-injection-javascript-hint
  await db.query(query);
  // ok: sql-injection-javascript-hint
  await db.query("SELECT * FROM users WHERE name = ?", ["fixed"]);
}
const safeId = Number(req.query.id);
const safeQuery = `SELECT * FROM accounts WHERE id = ${safeId}`;
// ok: sql-injection-javascript-hint
db.query(safeQuery);

// ruleid-next-line: sql-injection-javascript-hint
prisma.$queryRawUnsafe(`SELECT * FROM accounts WHERE id = ${req.query.id}`);
// ok: sql-injection-javascript-hint
prisma.$queryRawUnsafe("SELECT * FROM accounts WHERE id = ?", req.query.id);
// ok: sql-injection-javascript-hint
prisma.$queryRaw`SELECT * FROM accounts WHERE id = ${req.query.id}`;
// ok: sql-injection-javascript-hint
unrelated.$runSomething(`SELECT * FROM accounts WHERE id = ${req.query.id}`);


const safeBigInt = BigInt(req.query.id);
const safeBigIntQuery = `SELECT * FROM accounts WHERE id = ${safeBigInt}`;
// ok: sql-injection-javascript-hint
db.query(safeBigIntQuery);
