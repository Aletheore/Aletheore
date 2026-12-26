class ClientFactory {
  static Client client;
  static Client Get() {
    lock (gate) {
      if (client == null) {
        client = new Client();
      }
    }
    return client;
  }
}
