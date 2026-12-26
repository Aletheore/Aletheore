ZipEntry entry = new ZipEntry("C:\\Windows\\secrets.txt"); // ruleid: unsafe-archive-member-name
ZipEntry safe = new ZipEntry(file.getName()); // ok: unsafe-archive-member-name
