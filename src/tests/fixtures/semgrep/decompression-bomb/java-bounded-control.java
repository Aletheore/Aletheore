class BoundedUnpack {
  static final long MAX_ENTRY_BYTES = 8L * 1024 * 1024;

  void unpack(InputStream zip, OutputStream dst) throws Exception {
    byte[] buffer = new byte[64 * 1024];
    long total = 0;
    int read;
    while ((read = zip.read(buffer, 0, (int) Math.min(buffer.length, MAX_ENTRY_BYTES - total))) >= 0) { // ok: unbounded-archive-extraction
      total += read;
      if (total > MAX_ENTRY_BYTES) throw new IOException("entry too large");
      dst.write(buffer, 0, read);
    }
  }

  void unpackGzip(InputStream gzipInputStream, OutputStream dst, byte[] buffer) throws Exception {
    int read = gzipInputStream.read(buffer, 0, (int) Math.min(buffer.length, MAX_ENTRY_BYTES)); // ok: unbounded-archive-extraction
    if (read > 0) dst.write(buffer, 0, read);
  }
}
