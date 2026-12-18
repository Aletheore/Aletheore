function swallowed() {
  try { operation(); } catch (error) {} // ruleid: javascript-swallowed-exception
}

function handled() {
  try { operation(); } catch (error) { logError(error); } // ok: javascript-swallowed-exception
}
