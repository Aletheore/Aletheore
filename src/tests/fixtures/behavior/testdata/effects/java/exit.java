class S { Door door;
  void f() {
    System.exit(2);  // effect: exit 2
    Runtime.getRuntime().addShutdownHook(new Thread(this::g));  // effect: signal shutdown
    door.exit(2);  // not an effect
  }
}
