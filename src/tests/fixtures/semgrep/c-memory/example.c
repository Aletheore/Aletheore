void copy_arg(char *dst, char **argv) {
  strcpy(dst, argv[1]); // ruleid: c-memory-unsafe-copy-taint
}
