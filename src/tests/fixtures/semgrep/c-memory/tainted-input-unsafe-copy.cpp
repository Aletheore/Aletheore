#include <cstdio>
#include <cstdlib>
#include <cstring>

void copy_scanf_input(char *destination) {
    char input[64];
    std::scanf("%63s", input);
    std::strcpy(destination, input); // ruleid: c-memory-unsafe-copy-taint
}

void copy_environment_input(char *destination) {
    const char *input = std::getenv("USER");
    if (input != nullptr) {
        std::strcpy(destination, input); // ruleid: c-memory-unsafe-copy-taint
    }
}
