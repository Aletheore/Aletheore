class WeakCryptoJava {
  Object bad = javax.crypto.Cipher.getInstance("DES/CBC/PKCS5Padding"); // ruleid: weak-crypto-obsolete-algorithms
  Object badRc4 = javax.crypto.Cipher.getInstance("RC4"); // ruleid: weak-crypto-obsolete-algorithms
  Object safe = javax.crypto.Cipher.getInstance("AES/GCM/NoPadding"); // ok: weak-crypto-obsolete-algorithms
}
