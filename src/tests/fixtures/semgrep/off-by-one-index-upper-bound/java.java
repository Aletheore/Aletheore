class Example {
  int getValue(int[] values, int index) {
    if (index <= values.length) { // ruleid: off-by-one-index-upper-bound
      return values[index];
    }
    return 0;
  }
  int getSafe(int[] values, int index) { if (index < values.length) return values[index]; return 0; }
}
