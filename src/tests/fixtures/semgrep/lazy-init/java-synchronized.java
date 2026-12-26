class ClientFactory {
  static Client client;
  static Client get() {
    synchronized (ClientFactory.class) {
      if (client == null) {
        client = new Client();
      }
    }
    return client;
  }
}
