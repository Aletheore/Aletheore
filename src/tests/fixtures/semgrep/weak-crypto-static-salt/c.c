const char *salt = "constant-salt"; // ruleid: weak-crypto-static-salt
unsigned char salt2[16]; getrandom(salt2, sizeof(salt2), 0);
