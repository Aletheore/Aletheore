#include <openssl/ssl.h>

void insecure(SSL_CTX *ctx) {
    SSL_CTX_set_verify(ctx, SSL_VERIFY_NONE, NULL); // ruleid: c-tls-verification-disabled
}

void secure(SSL_CTX *ctx) {
    SSL_CTX_set_verify(ctx, SSL_VERIFY_PEER, NULL); // ok: c-tls-verification-disabled
}
