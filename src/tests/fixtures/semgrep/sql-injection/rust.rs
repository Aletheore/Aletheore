// ruleid-next-line: sql-injection-rust-hint
let name = std::env::args().nth(1).unwrap(); let sql = format!("SELECT * FROM accounts WHERE name = '{}'", name); sqlx::query(&sql);
// ok: sql-injection-rust-hint
sqlx::query("SELECT * FROM accounts WHERE name = ?").bind(std::env::args().nth(1));
let name = std::env::args().nth(1).unwrap();
let query = format!("SELECT * FROM accounts WHERE name = '{}'", name);
// ruleid-next-line: sql-injection-rust-hint
sqlx::query(&query);
let safe_id: i64 = std::env::args().nth(1).unwrap().parse::<i64>().unwrap();
let safe_query = format!("SELECT * FROM accounts WHERE id = {}", safe_id);
// ok: sql-injection-rust-hint
sqlx::query(&safe_query);
