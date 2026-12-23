#include <syslog.h>
void f(struct tree *t) {
  syslog(LOG_ERR, "x");  // effect: log error
  tree_log(t, "x");  // not an effect
}
