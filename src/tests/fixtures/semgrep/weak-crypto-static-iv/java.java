class Crypto { String iv = "0000000000000000"; // ruleid: weak-crypto-static-iv
byte[] iv2 = secureRandom.generateSeed(16); }
