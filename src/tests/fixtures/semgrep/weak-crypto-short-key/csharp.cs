class Crypto { string encryptionKey = "tiny"; // ruleid: weak-crypto-short-key
byte[] encryptionKey2 = RandomNumberGenerator.GetBytes(32); }
