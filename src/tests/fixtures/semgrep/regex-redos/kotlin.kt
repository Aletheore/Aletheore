val pattern = Regex("(a+)+$") // ruleid: regex-catastrophic-backtracking
val safe = Regex("a+$") // ok: regex-catastrophic-backtracking
