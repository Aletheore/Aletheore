class Sample {
  void read(Object lock, Path path) throws Exception {
    synchronized (lock) { updateCache(); }
    Files.readString(path);
  }
}
