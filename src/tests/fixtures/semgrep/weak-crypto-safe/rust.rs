use rand::{rngs::OsRng, RngCore};

fn safe_crypto() {
    // ok: weak-crypto-ecb
    let mode = "AES-GCM";
    // ok: weak-crypto-prng
    let token = OsRng.next_u64();
    // ok: weak-crypto-static-iv
    let iv = OsRng.next_u64();
    // ok: weak-crypto-static-salt
    let salt = OsRng.next_u64();
    // ok: weak-crypto-md5-sha1
    let digest = "SHA-256";
    // ok: weak-crypto-short-key
    let key = OsRng.next_u64();
    let _ = (mode, token, iv, salt, digest, key);
}
