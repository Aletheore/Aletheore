class Unpack {
 void unpack(InputStream zip, OutputStream dst) throws Exception {
  zip.transferTo(dst); // ruleid: unbounded-archive-extraction
  gzipInputStream.transferTo(dst); // ruleid: unbounded-archive-extraction
 }
}
