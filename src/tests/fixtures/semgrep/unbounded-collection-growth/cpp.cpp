void run(std::vector<int>& items) {
  while (true) {
    items.push_back(read_next()); // ruleid: cpp-unbounded-collection-growth
  }
}
