class Poller {
  void poll() throws Exception {
    while (true) { // ruleid: blocking-sleep-in-unbounded-loop-java
      Thread.sleep(1000);
    }
  }
}
