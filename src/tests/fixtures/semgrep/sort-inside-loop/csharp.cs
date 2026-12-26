class Sample {
  void Process(List<int> values, List<int> rows) {
    foreach (var row in rows) {
      values.Sort(); // ruleid: csharp-sort-inside-loop
    }
    values.Sort();
  }
}
