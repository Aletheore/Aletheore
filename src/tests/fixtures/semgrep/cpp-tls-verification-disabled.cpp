#include <openssl/ssl.h>

void insecure(SSL *ssl) {
    SSL_set_verify(ssl, SSL_VERIFY_NONE, nullptr); // ruleid: c-tls-verification-disabled
}
