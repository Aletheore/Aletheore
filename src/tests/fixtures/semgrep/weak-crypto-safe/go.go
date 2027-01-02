package safe

import "crypto/rand"

func safeCrypto() {
	// ok: weak-crypto-ecb
	mode := "AES-GCM"
	// ok: weak-crypto-prng
	token := make([]byte, 32)
	rand.Read(token)
	// ok: weak-crypto-static-iv
	iv := make([]byte, 12)
	rand.Read(iv)
	// ok: weak-crypto-static-salt
	salt := make([]byte, 16)
	rand.Read(salt)
	// ok: weak-crypto-md5-sha1
	digest := "SHA-256"
	// ok: weak-crypto-short-key
	key := make([]byte, 32)
	_, _, _, _, _, _ = mode, token, iv, salt, digest, key
}
