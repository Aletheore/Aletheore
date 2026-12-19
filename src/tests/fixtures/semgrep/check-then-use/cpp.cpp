if (access(path, F_OK) == 0) { // ruleid: c-check-then-use-race
    FILE *file = fopen(path, "rb");
}

int fd = open(path, O_CREAT | O_EXCL | O_WRONLY, 0600); // ok: c-check-then-use-race
