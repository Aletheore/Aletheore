void unpack(ZipEntry entry, Path destination, InputStream data) throws Exception {
    Path output = destination.resolve(entry.getName());
    Files.copy(data, output); // ruleid: java-archive-path-traversal
}

void unpackWithGeneratedName(ZipEntry entry, Path destination, InputStream data) throws Exception {
    Path output = destination.resolve("member.bin");
    Files.copy(data, output); // ok: java-archive-path-traversal
}

void unpackWithMemberBase(ZipEntry entry, Path destination, InputStream data) throws Exception {
    Path output = destination.resolve(Paths.get(entry.getName()).getFileName());
    Files.copy(data, output); // ok: java-archive-path-traversal
}
