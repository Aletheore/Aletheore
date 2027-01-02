const bad = crypto.createCipheriv("des-ede3-cbc", key, iv); // ruleid: weak-crypto-obsolete-algorithms
const badRc4 = crypto.createCipheriv("rc4", key, iv); // ruleid: weak-crypto-obsolete-algorithms
const safe = crypto.createCipheriv("aes-256-gcm", key, iv); // ok: weak-crypto-obsolete-algorithms
