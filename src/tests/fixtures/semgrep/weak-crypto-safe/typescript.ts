import { randomBytes, createHash } from "node:crypto";

// ok: weak-crypto-prng
const animationJitter: number = Math.random();

// ok: weak-crypto-ecb
const mode = "aes-256-gcm";
// ok: weak-crypto-prng
const token: Buffer = randomBytes(32);
// ok: weak-crypto-static-iv
const iv: Buffer = randomBytes(12);
// ok: weak-crypto-static-salt
const salt: Buffer = randomBytes(16);
// ok: weak-crypto-md5-sha1
const digest = createHash("sha256");
// ok: weak-crypto-short-key
const key: Buffer = randomBytes(32);
