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

router.post('/users', (r, res) => {
  const unsafe = `SELECT * FROM users WHERE name = '${r.query.name}'`;
  // ruleid-next-line: sql-injection-typescript-hint
  db.query(unsafe);
});

router.put('/users/:id', function (incoming, res) {
  const unsafe = `SELECT * FROM users WHERE name = '${incoming.params.name}'`;
  // ruleid-next-line: sql-injection-typescript-hint
  db.execute(unsafe);
});

const parserState = { query: { name: 'parser state' } };
const parserSql = `SELECT * FROM users WHERE name = '${parserState.query.name}'`;
// ok: sql-injection-typescript-hint
db.query(parserSql);
const safeId = Number(req.query.id);
const safeQuery = `SELECT * FROM accounts WHERE id = ${safeId}`;
// ok: sql-injection-typescript-hint
db.query(safeQuery);

// ruleid-next-line: sql-injection-typescript-hint
prisma.$executeRawUnsafe(`UPDATE accounts SET name = '${req.body.name}'`);
// ok: sql-injection-typescript-hint
prisma.$executeRawUnsafe("UPDATE accounts SET name = ?", req.body.name);
// ok: sql-injection-typescript-hint
prisma.$executeRaw`UPDATE accounts SET name = ${req.body.name}`;
// ok: sql-injection-typescript-hint
unrelated.$runSomething(`UPDATE accounts SET name = '${req.body.name}'`);
