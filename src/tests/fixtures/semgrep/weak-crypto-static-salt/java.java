class Crypto { String salt = "constant-salt"; // ruleid: weak-crypto-static-salt
byte[] salt2 = secureRandom.generateSeed(16); }
