using System.Text.RegularExpressions;

var pattern = new Regex("(a+)+$"); // ruleid: regex-catastrophic-backtracking
var safe = new Regex("a+$"); // ok: regex-catastrophic-backtracking
