const char *salt = "constant-salt"; // ruleid: weak-crypto-static-salt
auto salt2 = secure_random_bytes(16);
