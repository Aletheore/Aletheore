#include <stdio.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <unistd.h>

void copy_socket_input(int sock, char *destination) {
    char input[256];
    recv(sock, input, sizeof(input), 0);
    strcat(destination, input); // ruleid: c-buffer-overflow-taint
}

void copy_read_input(int fd, char *destination) {
    char input[256];
    read(fd, input, sizeof(input));
    sprintf(destination, "%s", input); // ruleid: c-buffer-overflow-taint
}

void copy_line_input(FILE *stream, char *destination) {
    char input[256];
    fgets(input, sizeof(input), stream);
    strcat(destination, input); // ruleid: c-buffer-overflow-taint
}

void copy_file_input(FILE *stream, char *destination) {
    char input[256];
    fread(input, 1, sizeof(input), stream);
    strcat(destination, input); // ruleid: c-buffer-overflow-taint
}

void copy_positioned_read_input(int fd, char *destination) {
    char input[256];
    pread(fd, input, sizeof(input), 0);
    strcat(destination, input); // ruleid: c-buffer-overflow-taint
}

void copy_datagram_input(int sock, char *destination) {
    char input[256];
    recvfrom(sock, input, sizeof(input), 0, NULL, NULL);
    strcat(destination, input); // ruleid: c-buffer-overflow-taint
}

void copy_legacy_line_input(char *destination) {
    char input[256];
    gets(input);
    strcat(destination, input); // ruleid: c-buffer-overflow-taint
}

void copy_scanf_input(char *destination) {
    char input[256];
    scanf("%255s", input);
    strcat(destination, input); // ruleid: c-buffer-overflow-taint
}

void copy_fscanf_input(FILE *stream, char *destination) {
    char input[256];
    fscanf(stream, "%255s", input);
    strcat(destination, input); // ruleid: c-buffer-overflow-taint
}

void copy_sscanf_input(const char *line, char *destination) {
    char input[256];
    sscanf(line, "%255s", input);
    strcat(destination, input); // ruleid: c-buffer-overflow-taint
}
