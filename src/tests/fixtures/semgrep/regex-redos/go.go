package main

var pattern = regexp.MustCompile("(a+)+$") // Go's regexp engine uses RE2 semantics; no catastrophic backtracking.
