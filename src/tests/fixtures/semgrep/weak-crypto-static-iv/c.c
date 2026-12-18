const char *iv = "0000000000000000"; // ruleid: weak-crypto-static-iv
unsigned char iv2[16]; getrandom(iv2, sizeof(iv2), 0);
