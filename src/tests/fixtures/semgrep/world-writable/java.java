Files.setPosixFilePermissions(path, PosixFilePermissions.fromString("rwxrwxrwx")); // ruleid: world-writable-permissions
Files.setPosixFilePermissions(path, PosixFilePermissions.fromString("rwx------"));
