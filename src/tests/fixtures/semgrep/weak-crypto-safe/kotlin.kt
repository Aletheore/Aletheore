import java.security.MessageDigest
import java.security.SecureRandom

fun safeCrypto() {
    val secure = SecureRandom()
    // ok: weak-crypto-ecb
    val mode = "AES/GCM/NoPadding"
    // ok: weak-crypto-prng
    val token = ByteArray(32).also(secure::nextBytes)
    // ok: weak-crypto-static-iv
    val iv = ByteArray(12).also(secure::nextBytes)
    // ok: weak-crypto-static-salt
    val salt = ByteArray(16).also(secure::nextBytes)
    // ok: weak-crypto-md5-sha1
    val digest = MessageDigest.getInstance("SHA-256")
    // ok: weak-crypto-short-key
    val key = ByteArray(32).also(secure::nextBytes)
    listOf(mode, token, iv, salt, digest, key)
}
