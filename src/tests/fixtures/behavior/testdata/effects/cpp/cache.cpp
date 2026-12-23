#include <sw/redis++/redis++.h>
void f(sw::redis::Redis &redis, Settings &m) {
  redis.set("user:1", "x");  // effect: write user:1
  m.set("user:2", "x");  // not an effect
}
