import java.util.List;
class Sample {
  void process(List<Integer> values, List<Integer> rows) {
    for (Integer row : rows) {
      values.sort(null); // ruleid: java-sort-inside-loop
    }
    values.sort(null);
  }
}
