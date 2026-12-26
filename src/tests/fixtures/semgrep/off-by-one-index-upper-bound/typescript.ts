function getValue(values: number[], index: number) {
  if (index <= values.length) { // ruleid: off-by-one-index-upper-bound
    return values[index];
  }
}
function getSafe(values: number[], index: number) { if (index < values.length) return values[index]; }
