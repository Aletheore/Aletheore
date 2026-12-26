Files.walk(root, FileVisitOption.FOLLOW_LINKS).forEach(this::process); // ruleid: java-follow-symlinks
Files.walk(root).forEach(this::process); // ok: java-follow-symlinks
