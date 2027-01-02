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
    Files.copy(data, output); // ruleid: java-archive-path-traversal
}

class FluentArchiveUnpack {
    void unpack(ZipEntry entry, File destination, InputStream data) throws Exception {
        String entryName = entry.getName();
        File output = new File(destination, entryName);
        output.createNewFile(); // ruleid: java-archive-path-traversal
        FileUtils.copy(data, output); // ruleid: java-archive-path-traversal
    }
}

class UnsafeZip4jExtraction {
    private void initExtractFile(FileHeader fileHeader, String outPath,
            UnzipParameters parameters, String newFileName, ProgressMonitor monitor)
            throws ZipException {
        new UnzipEngine(zipModel, fileHeader); // ruleid: java-zip4j-extraction-path-not-contained
    }
}

class SafeZip4jExtraction {
    private void initExtractFile(FileHeader fileHeader, String outPath,
            UnzipParameters parameters, String newFileName, ProgressMonitor monitor)
            throws ZipException {
        String completePath = outPath + fileHeader.getFileName();
        if (!new File(completePath).getCanonicalPath().startsWith(
                new File(outPath).getCanonicalPath() + File.separator)) {
            throw new ZipException("archive path escapes output root");
        }
        new UnzipEngine(zipModel, fileHeader); // ok: java-zip4j-extraction-path-not-contained
    }
}
