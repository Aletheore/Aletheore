Pattern pattern = Pattern.compile("(a+)+$"); // ruleid: regex-catastrophic-backtracking
Pattern safe = Pattern.compile("a+$"); // ok: regex-catastrophic-backtracking
