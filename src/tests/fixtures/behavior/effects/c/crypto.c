#include <openssl/md5.h>
#include <stdlib.h>
void f(unsigned char *x, unsigned char *o, struct bag *b) {
  MD5(x, 1, o);  // effect: hash MD5
  rand();  // effect: random insecure
  bag_MD5(b);  // not an effect
}
