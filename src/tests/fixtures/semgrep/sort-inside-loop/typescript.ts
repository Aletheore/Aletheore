function process(values: number[], rows: number[]): void {
  for (const row of rows) {
    values.sort(); // ruleid: javascript-sort-inside-loop
  }
  values.sort();
}
