// ruleid-next-line: sql-injection-rust-hint
let name = std::env::args().nth(1).unwrap(); let sql = format!("SELECT * FROM accounts WHERE name = '{}'", name); sqlx::query(&sql);
// ok: sql-injection-rust-hint
sqlx::query("SELECT * FROM accounts WHERE name = ?").bind(std::env::args().nth(1));
let name = std::env::args().nth(1).unwrap();
let query = format!("SELECT * FROM accounts WHERE name = '{}'", name);
// ruleid-next-line: sql-injection-rust-hint
sqlx::query(&query);
