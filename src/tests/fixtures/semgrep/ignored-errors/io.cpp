#include <cstdio>
void run(FILE *f, const char *data) {
    fwrite(data, 1, 1, f); // ruleid: c-ignored-io-result
    if (fclose(f) != 0) { return; }
}
