package example

import "regexp"

var pattern = regexp.MustCompile("(?m)^name=.*$") // ruleid: crlf-sensitive-multiline-regex
var portable = regexp.MustCompile("(?m)^name=.*\\r?$")
