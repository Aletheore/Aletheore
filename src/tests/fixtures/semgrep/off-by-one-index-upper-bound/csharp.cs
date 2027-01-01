class Example {
  int GetValue(int[] values, int index) {
    if (index <= values.Length) { // ruleid: off-by-one-index-upper-bound
      return values[index];
    }
    return 0;
  }
  int GetSafe(int[] values, int index) { if (index < values.Length) return values[index]; return 0; }
}
