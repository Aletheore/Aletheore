class Sample {
  void read(Object lock, Path path) throws Exception {
    synchronized (lock) {
      // ruleid-next-line: java-lock-held-across-io
      Files.readString(path);
    }
  }
}
