#include <stdio.h>

int append_input(int argc, char **argv, char *buffer, size_t capacity) {
    if (argc < 2) return 0;
    snprintf(buffer, capacity, "%s", argv[1]); // ok: c-buffer-overflow-taint
    return 1;
}
