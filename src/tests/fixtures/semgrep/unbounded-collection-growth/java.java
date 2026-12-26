import java.util.*;
class Sample {
  void run(List<String> items) {
    while (true) {
      items.add(readNext()); // ruleid: java-unbounded-collection-growth
    }
  }
}
