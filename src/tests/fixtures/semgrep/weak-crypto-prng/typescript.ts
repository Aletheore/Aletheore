const key: number = Math.random(); // ruleid: weak-crypto-prng
const secureKey = crypto.getRandomValues(new Uint8Array(32));
