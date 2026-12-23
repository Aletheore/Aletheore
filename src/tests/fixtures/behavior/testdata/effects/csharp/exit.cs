class S { Door door;
  void F() {
    Environment.Exit(2);  // effect: exit 2
    door.Exit(2);  // not an effect
  }
}
