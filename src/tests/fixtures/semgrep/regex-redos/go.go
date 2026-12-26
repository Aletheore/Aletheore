package main

var pattern = regexp.MustCompile("(a+)+$") // ok: regex-catastrophic-backtracking; Go's regexp engine uses RE2 semantics.
