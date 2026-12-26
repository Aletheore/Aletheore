#include <algorithm>
void process(std::vector<int>& values, int count) {
  for (int i = 0; i < count; ++i) {
    std::sort(values.begin(), values.end()); // ruleid: cpp-sort-inside-loop
  }
  std::sort(values.begin(), values.end());
}
