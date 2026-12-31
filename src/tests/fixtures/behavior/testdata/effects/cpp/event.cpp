#include <librdkafka/rdkafkacpp.h>
void f(RdKafka::Producer *p, Sock &sock) {
  p->produce("orders", -1, 0, x, 1, 0, 0, 0, 0);  // effect: publish orders
  sock.produce("orders");  // not an effect
}
