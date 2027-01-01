#include <unistd.h>
void run(int fd, const char *data) {
    write(fd, data, 1); // ruleid: c-ignored-io-result
    if (write(fd, data, 1) < 0) { return; }
}
