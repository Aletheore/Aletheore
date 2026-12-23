#include <openssl/evp.h>
#include <random>
void f(Bag &bag) {
  EVP_md5();  // effect: hash md5
  std::rand();  // effect: random insecure
  bag.EVP_md5();  // not an effect
}
