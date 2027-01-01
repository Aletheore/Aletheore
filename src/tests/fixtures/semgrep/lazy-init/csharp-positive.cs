class ClientFactory {
  static Client client;
  static Client Get() {
    // ruleid-next-line: csharp-unsynchronized-lazy-init
    if (client == null) {
      client = new Client();
    }
    return client;
  }
}
