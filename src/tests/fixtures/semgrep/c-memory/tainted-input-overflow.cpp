#include <cstdio>
#include <cstring>
#include <iostream>
#include <sys/socket.h>
#include <unistd.h>

void copy_positioned_read_input(int fd, char *destination) {
    char input[256];
    pread(fd, input, sizeof(input), 0);
    std::strcat(destination, input); // ruleid: c-buffer-overflow-taint
}

void copy_datagram_input(int sock, char *destination) {
    char input[256];
    recvfrom(sock, input, sizeof(input), 0, nullptr, nullptr);
    std::strcat(destination, input); // ruleid: c-buffer-overflow-taint
}

void copy_legacy_line_input(char *destination) {
    char input[256];
    gets(input);
    std::strcat(destination, input); // ruleid: c-buffer-overflow-taint
}

void copy_standard_stream_input(char *destination) {
    char input[256];
    std::cin.read(input, sizeof(input));
    std::strcat(destination, input); // ruleid: c-buffer-overflow-taint
}

void copy_namespaced_fgets_input(char *destination) {
    char input[256];
    std::fgets(input, sizeof(input), stdin);
    std::strcat(destination, input); // ruleid: c-buffer-overflow-taint
}

void copy_namespaced_fread_input(char *destination) {
    char input[256];
    std::fread(input, 1, sizeof(input), stdin);
    std::strcat(destination, input); // ruleid: c-buffer-overflow-taint
}
