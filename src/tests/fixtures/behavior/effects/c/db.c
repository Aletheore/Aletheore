#include <sqlite3.h>
void f(sqlite3 *db, struct album *a) {
  sqlite3_exec(db, "INSERT INTO orders (id) VALUES (1)", 0, 0, 0);  // effect: write orders
  album_exec(a, "INSERT INTO orders");  // not an effect
}
