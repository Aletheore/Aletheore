class CopyArchiveEntry {
  void unpack(InputStream zipInputStream, Path destination) throws Exception {
    Files.copy(zipInputStream, destination); // ruleid: unbounded-archive-extraction
  }

  void copyOrdinaryFile(InputStream source, Path destination) throws Exception {
    Files.copy(source, destination); // ok: unbounded-archive-extraction
  }
}
