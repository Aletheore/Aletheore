#include <libpq-fe.h>
void f(PGconn *c, struct bank *b) {
  PQexec(c, "BEGIN");  // effect: begin
  bank_exec(b, "BEGIN");  // not an effect
}
