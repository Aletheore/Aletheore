let pattern = try NSRegularExpression(pattern: "(a+)+$") // ruleid: regex-catastrophic-backtracking
let safe = try NSRegularExpression(pattern: "a+$") // ok: regex-catastrophic-backtracking
