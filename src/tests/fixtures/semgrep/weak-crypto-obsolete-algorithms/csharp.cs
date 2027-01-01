var bad = DES.Create(); // ruleid: weak-crypto-obsolete-algorithms
var badRc4 = new RC4CryptoServiceProvider(); // ruleid: weak-crypto-obsolete-algorithms
var safe = AesGcm.Create(); // ok: weak-crypto-obsolete-algorithms
