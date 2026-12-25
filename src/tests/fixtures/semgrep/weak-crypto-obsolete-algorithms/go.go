package sample
func weak() { _, _ = des.NewTripleDESCipher(key) // ruleid: weak-crypto-obsolete-algorithms
}
func weakRc4() { _, _ = rc4.NewCipher(key) // ruleid: weak-crypto-obsolete-algorithms
}
func safe() { _, _ = aes.NewCipher(key) // ok: weak-crypto-obsolete-algorithms
}
