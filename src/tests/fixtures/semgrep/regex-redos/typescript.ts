const pattern: RegExp = new RegExp("(a|aa)+$"); // ruleid: regex-catastrophic-backtracking
const safe: RegExp = new RegExp("a+$"); // ok: regex-catastrophic-backtracking
