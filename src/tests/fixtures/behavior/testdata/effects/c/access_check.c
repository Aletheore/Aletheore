#include <unistd.h>
int f(struct doc *d) {
  if (geteuid() != 0) { return -1; }  // effect: role geteuid() != 0
  if (d->empty) { return -1; }  // not an effect
  return 0;
}
