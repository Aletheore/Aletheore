String path = base + "/" + relative; // ruleid: java-hardcoded-path-separator
Path safe = Path.of(base).resolve(relative);
