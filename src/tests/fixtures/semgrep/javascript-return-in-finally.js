function hidesError() {
  try { throw new Error("failed"); } finally { return null; } // ruleid: javascript-return-in-finally
}

function preservesReturn() {
  try { return 1; } finally { cleanup(); } // ok: javascript-return-in-finally
}
