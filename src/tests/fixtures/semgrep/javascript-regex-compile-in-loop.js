function compilePerItem(patterns) {
  for (const pattern of patterns) {
    new RegExp(pattern); // ruleid: javascript-regex-compile-in-loop
    new RegExp("fixed"); // ruleid: javascript-regex-compile-in-loop
  }
}

function reuseCompiled(values) {
  const pattern = new RegExp("fixed");
  for (const value of values) { // ok: javascript-regex-compile-in-loop
    pattern.test(value);
  }
}
