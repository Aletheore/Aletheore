#include <stdlib.h>
#include <signal.h>
void f(struct door *d) {
  signal(SIGTERM, g);  // effect: signal SIGTERM
  door_exit(d, 2);  // not an effect
  exit(2);  // effect: exit 2
}
