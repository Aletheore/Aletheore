void read_file(char *path) {
  if (access(path, F_OK) == 0) { // ruleid: c-toctou-path-hint
    FILE *fp = fopen(path, "r");
  }
}

void read_after_stat(char *path) {
  struct stat info;
  if (stat(path, &info) == 0) { // ruleid: c-toctou-path-hint
    FILE *fp = fopen(path, "r");
  }
}

void read_after_lstat(char *path) {
  struct stat info;
  if (lstat(path, &info) == 0) { // ruleid: c-toctou-path-hint
    FILE *fp = fopen(path, "r");
  }
}
