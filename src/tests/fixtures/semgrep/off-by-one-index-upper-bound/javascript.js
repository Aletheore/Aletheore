function getValue(values, index) {
  if (index <= values.length) { // ruleid: off-by-one-index-upper-bound
    return values[index];
  }
}
function getSafe(values, index) { if (index < values.length) return values[index]; }
