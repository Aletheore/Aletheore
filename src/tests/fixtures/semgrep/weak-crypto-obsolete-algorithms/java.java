class WeakCryptoJava {
  Object bad = javax.crypto.Cipher.getInstance("DES/CBC/PKCS5Padding"); // ruleid: weak-crypto-obsolete-algorithms
  Object safe = javax.crypto.Cipher.getInstance("AES/GCM/NoPadding"); // ok: weak-crypto-obsolete-algorithms
}
