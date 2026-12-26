function compilePerItem(patterns: string[]): void {
  for (const pattern of patterns) {
    new RegExp(pattern); // ruleid: javascript-regex-compile-in-loop
    new RegExp("fixed"); // ruleid: javascript-regex-compile-in-loop
  }
}
function reuseCompiled(values: string[]): void {
  const pattern = new RegExp("fixed");
  for (const value of values) { pattern.test(value); }
}
