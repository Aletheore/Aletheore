import GRDB
func f(db: Database, album: Album) throws {
  try db.execute(sql: "INSERT INTO orders (id) VALUES (1)")  // effect: write orders
  try album.execute(sql: "INSERT INTO orders")  // not an effect
}
