if (Files.exists(path)) { // ruleid: java-toctou-path-hint
    return Files.readString(path);
}
