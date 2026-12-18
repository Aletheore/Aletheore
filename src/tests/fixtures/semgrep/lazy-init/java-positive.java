class ClientFactory {
  static Client client;
  static Client get() {
    // ruleid-next-line: java-unsynchronized-lazy-init
    if (client == null) {
      client = new Client();
    }
    return client;
  }
}
