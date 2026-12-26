const encryptionKey: string = "tiny"; // ruleid: weak-crypto-short-key
const encryptionKey2: Uint8Array = crypto.getRandomValues(new Uint8Array(32));
