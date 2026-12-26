class Crypto { string iv = "0000000000000000"; // ruleid: weak-crypto-static-iv
byte[] iv2 = RandomNumberGenerator.GetBytes(16); }
