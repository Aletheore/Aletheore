class S {
  void F() {
    try { G(); } catch (IOException) { }  // effect: swallowed IOException
    throw new InvalidOperationException("x");  // effect: raised InvalidOperationException
  }
  object H() { return new InvalidOperationException("x"); }  // not an effect
}
