class Crypto { string salt = "constant-salt"; // ruleid: weak-crypto-static-salt
byte[] salt2 = RandomNumberGenerator.GetBytes(16); }
