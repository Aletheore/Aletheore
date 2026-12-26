for (const candidate of candidates) {
  if (existingValues.includes(candidate)) { // ruleid: javascript-linear-membership-in-loop
    matches.push(candidate);
  }
}

const existingSet = new Set(existingValues);
for (const candidate of candidates) {
  if (existingSet.has(candidate)) matches.push(candidate);
}
