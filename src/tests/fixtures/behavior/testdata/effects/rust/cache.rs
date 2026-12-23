use redis::Commands;
fn f(con: &mut redis::Connection, m: &mut Settings) {
    con.set_ex("user:1", "x", 60);  // effect: write user:1
    m.set_ex("user:2", "x", 60);  // not an effect
}
