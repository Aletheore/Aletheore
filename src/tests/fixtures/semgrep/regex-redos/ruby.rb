pattern = Regexp.new('(a+)+$') # ruleid: regex-catastrophic-backtracking
safe = Regexp.new('a+$') # ok: regex-catastrophic-backtracking
