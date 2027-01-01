#include <string.h>

int append_input(int argc, char **argv, char *buffer) {
    if (argc < 2) return 0;
    strcat(buffer, argv[1]); // ruleid: c-buffer-overflow-taint
    return 1;
}
