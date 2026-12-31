#include <errno.h>
int f(int x) {
  if (x) { return -EINVAL; }  // effect: returned EINVAL
  return -1;  // not an effect
}
