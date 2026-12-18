auto unsafe = tempnam(directory, prefix); // ruleid: c-predictable-temp-file
auto secure = mkstemp(buffer);
