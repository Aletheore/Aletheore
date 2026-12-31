void f() {
  try { g(); } catch (const IOError &e) { }  // effect: swallowed IOError
  throw std::runtime_error("x");  // effect: raised std::runtime_error
}
std::runtime_error h() { return std::runtime_error("x"); }  // not an effect
