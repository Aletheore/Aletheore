#include <stdio.h>
#include <sys/socket.h>

void copy_input_safely(int sock) {
    char input[256];
    char output[64];
    recv(sock, input, sizeof(input), 0);
    snprintf(output, sizeof(output), "%s", input); // ok: c-buffer-overflow-taint
}
