#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

void recv_input(int socket_fd) {
    char input[64];
    char destination[8];
    recv(socket_fd, input, sizeof(input), 0);
    strcpy(destination, input); // ruleid: c-memory-unsafe-copy-taint
}

void read_input(int file_descriptor) {
    char input[64];
    char destination[8];
    read(file_descriptor, input, sizeof(input));
    strcpy(destination, input); // ruleid: c-memory-unsafe-copy-taint
}

void fgets_input(FILE *stream) {
    char input[64];
    char destination[8];
    fgets(input, sizeof(input), stream);
    strcpy(destination, input); // ruleid: c-memory-unsafe-copy-taint
}

void fread_input(FILE *stream) {
    char input[64];
    char destination[8];
    fread(input, 1, sizeof(input), stream);
    strcpy(destination, input); // ruleid: c-memory-unsafe-copy-taint
}
