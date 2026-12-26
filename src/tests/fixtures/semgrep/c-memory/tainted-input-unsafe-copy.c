#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

void copy_read_input(int fd, char *destination) {
    char input[64];
    read(fd, input, sizeof(input));
    strcpy(destination, input); // ruleid: c-memory-unsafe-copy-taint
}

void copy_socket_input(int socket_fd, char *destination) {
    char input[64];
    recv(socket_fd, input, sizeof(input), 0);
    strcpy(destination, input); // ruleid: c-memory-unsafe-copy-taint
}

void copy_line_input(FILE *stream, char *destination) {
    char input[64];
    fgets(input, sizeof(input), stream);
    strcpy(destination, input); // ruleid: c-memory-unsafe-copy-taint
}

void copy_file_input(FILE *stream, char *destination) {
    char input[64];
    fread(input, 1, sizeof(input), stream);
    strcpy(destination, input); // ruleid: c-memory-unsafe-copy-taint
}

void copy_environment_input(char *destination) {
    const char *input = getenv("USER");
    if (input != NULL) {
        strcpy(destination, input); // ruleid: c-memory-unsafe-copy-taint
    }
}
