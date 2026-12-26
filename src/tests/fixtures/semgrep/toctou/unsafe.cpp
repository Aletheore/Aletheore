void read_file(char *path) {
  if (access(path, F_OK) == 0) { // ruleid: c-toctou-path-hint
    FILE *fp = fopen(path, "r");
  }
}
