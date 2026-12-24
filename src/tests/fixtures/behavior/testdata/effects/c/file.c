#include <stdio.h>
void f(struct shop *s) {
  FILE *h = fopen("/data/a.txt", "w");  // effect: write /data/a.txt
  remove("/data/a.txt");  // effect: delete /data/a.txt
  shop_remove(s, "a");  // not an effect
}
