class S {
  void f() {
    try { g(); } catch (IOException e) { }  // effect: swallowed IOException
    throw new IllegalStateException("x");  // effect: raised IllegalStateException
  }
  Object h() { return new IllegalStateException("x"); }  // not an effect
}
