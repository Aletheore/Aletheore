function hidesError(): null {
  try { throw new Error("failed"); } finally { return null; } // ruleid: javascript-return-in-finally
}

function preservesReturn(): number {
  try { return 1; } finally { cleanup(); } // ok: javascript-return-in-finally
}
