class Sample {
  void Run(List<string> items) {
    while (true) {
      items.Add(ReadNext()); // ruleid: csharp-unbounded-collection-growth
    }
  }
}
