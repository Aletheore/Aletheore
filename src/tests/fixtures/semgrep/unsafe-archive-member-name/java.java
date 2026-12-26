ZipEntry entry = new ZipEntry("../secrets.txt"); // ruleid: unsafe-archive-member-name
ZipEntry safe = new ZipEntry(file.getName()); // ok: unsafe-archive-member-name
