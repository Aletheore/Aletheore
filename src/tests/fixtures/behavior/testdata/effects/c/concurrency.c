#include <pthread.h>
#include <unistd.h>
void f(struct cat *c) {
  pthread_create(&t, NULL, g, NULL);  // effect: spawn g
  sleep(5);  // effect: sleep 5
  cat_sleep(c, 5);  // not an effect
}
