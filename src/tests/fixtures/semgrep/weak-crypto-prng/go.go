package crypto
import "math/rand"
key := rand.Intn(10) // ruleid: weak-crypto-prng
secureKey, _ := cryptoRand.Read(buffer)
