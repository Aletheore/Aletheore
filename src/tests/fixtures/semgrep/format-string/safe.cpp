void log_arg(char **argv) {
  printf("%s", argv[1]); // ok: c-format-string-taint
}
