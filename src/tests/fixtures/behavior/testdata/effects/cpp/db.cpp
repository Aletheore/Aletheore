#include <pqxx/pqxx>
void f(pqxx::work &w, Album &album) {
  w.exec("INSERT INTO orders (id) VALUES (1)");  // effect: write orders
  album.exec("INSERT INTO orders");  // not an effect
}
