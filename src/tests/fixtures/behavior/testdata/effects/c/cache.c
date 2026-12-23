#include <hiredis/hiredis.h>
void f(redisContext *c, struct bag *b) {
  redisCommand(c, "SETEX user:1 60 x");  // effect: write user:1
  bagCommand(b, "SETEX user:2 60 x");  // not an effect
}
