#include <pqxx/pqxx>
void f(pqxx::connection &c, Bank &bank) {
  pqxx::work w(c);  // effect: begin
  bank.work(c);  // not an effect
}
