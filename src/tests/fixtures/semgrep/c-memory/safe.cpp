void copy_arg(char *dst, size_t capacity, char **argv) {
  snprintf(dst, capacity, "%s", argv[1]); // ok: c-memory-unsafe-copy-taint
}
