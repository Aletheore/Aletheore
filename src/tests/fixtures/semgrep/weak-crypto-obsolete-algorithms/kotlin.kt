class WeakCryptoKotlin {
    val bad = javax.crypto.Cipher.getInstance("DESede/ECB/PKCS5Padding") // ruleid: weak-crypto-obsolete-algorithms
    val badRc4 = javax.crypto.Cipher.getInstance("RC4") // ruleid: weak-crypto-obsolete-algorithms
    val safe = javax.crypto.Cipher.getInstance("AES/GCM/NoPadding") // ok: weak-crypto-obsolete-algorithms
}
