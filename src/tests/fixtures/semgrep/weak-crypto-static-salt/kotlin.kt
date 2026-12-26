val salt = "constant-salt" // ruleid: weak-crypto-static-salt
val salt2 = secureRandom.generateSeed(16)
