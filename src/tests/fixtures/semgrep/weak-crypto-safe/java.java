import java.security.MessageDigest;
import java.security.SecureRandom;

class SafeCrypto {
  void useSecurePrimitives() throws Exception {
    SecureRandom secure = new SecureRandom();
    // ok: weak-crypto-ecb
    String mode = "AES/GCM/NoPadding";
    // ok: weak-crypto-prng
    byte[] token = new byte[32]; secure.nextBytes(token);
    // ok: weak-crypto-static-iv
    byte[] iv = new byte[12]; secure.nextBytes(iv);
    // ok: weak-crypto-static-salt
    byte[] salt = new byte[16]; secure.nextBytes(salt);
    // ok: weak-crypto-md5-sha1
    MessageDigest digest = MessageDigest.getInstance("SHA-256");
    // ok: weak-crypto-short-key
    byte[] key = new byte[32]; secure.nextBytes(key);
  }
}
