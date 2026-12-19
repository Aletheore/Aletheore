const pattern = new RegExp("(a+)+$"); // ruleid: regex-catastrophic-backtracking
const safe = new RegExp("a+$"); // ok: regex-catastrophic-backtracking
const safeDisjointAlternatives = new RegExp("(cat|dog)+$"); // ok: regex-catastrophic-backtracking
