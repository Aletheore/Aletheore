#include <cstdio>

int format_input(int argc, char **argv, char *buffer) {
    if (argc < 2) return 0;
    std::sprintf(buffer, "%s", argv[1]); // ruleid: c-buffer-overflow-taint
    return 1;
}
