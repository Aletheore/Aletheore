void read_file(char *path) {
  FILE *fp = fopen(path, "r"); // ok: c-toctou-path-hint
  if (fp == NULL) return;
}
