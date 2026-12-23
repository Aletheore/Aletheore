#include <cpr/cpr.h>
void f(Queue &q) {
  cpr::Post(cpr::Url{"https://x.io/pay"}, cpr::Timeout{5000});  // effect: POST /pay
  q.Post("x");  // not an effect
}
