if (Files.exists(markerPath)) { // ok: java-toctou-path-hint
    return Files.readString(path);
}
return Files.readString(path); // ok: java-toctou-path-hint
