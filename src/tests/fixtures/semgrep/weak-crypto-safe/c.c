#include <openssl/rand.h>
#include <stddef.h>

void safe_crypto(void) {
    /* ok: weak-crypto-ecb */
    const char *mode = "AES-GCM";
    /* ok: weak-crypto-prng */
    unsigned char token[32]; RAND_bytes(token, sizeof token);
    /* ok: weak-crypto-static-iv */
    unsigned char iv[12]; RAND_bytes(iv, sizeof iv);
    /* ok: weak-crypto-static-salt */
    unsigned char salt[16]; RAND_bytes(salt, sizeof salt);
    /* ok: weak-crypto-md5-sha1 */
    const char *digest = "SHA-256";
    /* ok: weak-crypto-short-key */
    unsigned char key[32]; RAND_bytes(key, sizeof key);
    (void)mode; (void)digest;
}
