class Handler {
    bool Handle() {
        var value = Request.Query["value"];
        var first = Regex.IsMatch(value, "(a+)+$"); // ruleid: csharp-regex-redos-taint-hint
        return first || Regex.IsMatch(value, "((a|b)+)+$", RegexOptions.IgnoreCase); // ruleid: csharp-regex-redos-taint-hint
    }
}
