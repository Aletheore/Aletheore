const { Pool } = require("pg");
const pool = new Pool();
async function f(list) {
  await pool.query("INSERT INTO orders (id) VALUES (1)");  // effect: write orders
  await pool.query("SELECT * FROM users");  // effect: read users
  list.query("INSERT");  // not an effect
}
