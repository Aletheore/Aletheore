char *unsafe = mktemp(buffer); // ruleid: c-predictable-temp-file
char *also_unsafe = tempnam(directory, prefix); // ruleid: c-predictable-temp-file
int fd = mkstemp(buffer); // ok: c-predictable-temp-file
