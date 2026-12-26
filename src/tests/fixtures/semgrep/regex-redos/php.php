preg_match('/(a+)+$/', $input); // ruleid: regex-catastrophic-backtracking
preg_match('/a+$/', $input); // ok: regex-catastrophic-backtracking
