const salt: string = "constant-salt"; // ruleid: weak-crypto-static-salt
const salt2: Uint8Array = crypto.getRandomValues(new Uint8Array(16));
