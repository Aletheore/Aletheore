class S { static int total; int mine;
  void f(int n) {
    total += n;  // effect: write total
    int local = 0;
    local += n;  // not an effect
  }
}
