class NetworkTest {
  void testNetwork() throws Exception {
    System.currentTimeMillis(); // ruleid: test-network-or-clock-dependency
    fakeClient.get("/local");
  }
}
