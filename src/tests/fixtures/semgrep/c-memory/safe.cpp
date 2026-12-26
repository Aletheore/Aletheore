#include <cstdio>
#include <cstring>

void copy_arg(char *dst, size_t capacity, char **argv) {
  snprintf(dst, capacity, "%s", argv[1]); // ok: c-memory-unsafe-copy-taint
}

void copy_constant(char *dst) {
  char buffer[8];
  std::strcpy(buffer, "ok"); // ok: c-memory-unsafe-copy-taint
  std::snprintf(dst, 8, "%s", buffer); // ok: c-memory-unsafe-copy-taint
}
