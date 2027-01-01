function swallowed(): void {
  try { operation(); } catch (error) {} // ruleid: javascript-swallowed-exception
}

function handled(): void {
  try { operation(); } catch (error) { logError(error); } // ok: javascript-swallowed-exception
}
