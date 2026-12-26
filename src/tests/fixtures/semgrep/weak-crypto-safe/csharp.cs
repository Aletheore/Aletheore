using System.Security.Cryptography;

class SafeCrypto {
    void UseSecurePrimitives() {
        // ok: weak-crypto-ecb
        var mode = "AES-GCM";
        // ok: weak-crypto-prng
        var token = RandomNumberGenerator.GetBytes(32);
        // ok: weak-crypto-static-iv
        var iv = RandomNumberGenerator.GetBytes(12);
        // ok: weak-crypto-static-salt
        var salt = RandomNumberGenerator.GetBytes(16);
        // ok: weak-crypto-md5-sha1
        var digest = SHA256.HashData(new byte[] { 1 });
        // ok: weak-crypto-short-key
        var key = RandomNumberGenerator.GetBytes(32);
    }
}
