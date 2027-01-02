const iv: string = "0000000000000000"; // ruleid: weak-crypto-static-iv
const iv2: Uint8Array = crypto.getRandomValues(new Uint8Array(16));
