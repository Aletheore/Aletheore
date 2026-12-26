for (var item of items) { // ruleid: javascript-loop-variable-closure-capture
  setTimeout(() => item, 0);
}

for (let item of items) {
  setTimeout(() => item, 0);
}
