import CryptoKit
import Security

func safeCrypto() {
    // ok: weak-crypto-ecb
    let mode = "AES-GCM"
    // ok: weak-crypto-prng
    var token = [UInt8](repeating: 0, count: 32)
    SecRandomCopyBytes(kSecRandomDefault, token.count, &token)
    // ok: weak-crypto-static-iv
    var iv = [UInt8](repeating: 0, count: 12)
    SecRandomCopyBytes(kSecRandomDefault, iv.count, &iv)
    // ok: weak-crypto-static-salt
    var salt = [UInt8](repeating: 0, count: 16)
    SecRandomCopyBytes(kSecRandomDefault, salt.count, &salt)
    // ok: weak-crypto-md5-sha1
    let digest = SHA256.hash(data: Data("value".utf8))
    // ok: weak-crypto-short-key
    let key = SymmetricKey(size: .bits256)
    _ = (mode, token, iv, salt, digest, key)
}
