const char *encryption_key = "tiny"; // ruleid: weak-crypto-short-key
unsigned char encryption_key2[32]; getrandom(encryption_key2, sizeof(encryption_key2), 0);
