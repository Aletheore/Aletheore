const crypto = require("crypto");

// ok: weak-crypto-prng
const animationJitter = Math.random();

// ok: weak-crypto-ecb
const mode = "aes-256-gcm";
// ok: weak-crypto-prng
const token = crypto.randomBytes(32);
// ok: weak-crypto-static-iv
const iv = crypto.randomBytes(12);
// ok: weak-crypto-static-salt
const salt = crypto.randomBytes(16);
// ok: weak-crypto-md5-sha1
const digest = crypto.createHash("sha256");
// ok: weak-crypto-short-key
const key = crypto.randomBytes(32);
