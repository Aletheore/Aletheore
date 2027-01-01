function process(values, rows) {
  for (const row of rows) {
    values.sort(); // ruleid: javascript-sort-inside-loop
  }
  values.sort();
}
