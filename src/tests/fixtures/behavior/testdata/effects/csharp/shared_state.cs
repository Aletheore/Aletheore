class S { static int total;
  void F(int n) {
    total += n;  // effect: write total
    int local = 0;
    local += n;  // not an effect
  }
}
