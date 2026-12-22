class Handler {
    bool Handle() {
        var value = Request.Query["value"];
        return Regex.IsMatch(value, "(a+)+$"); // ruleid: csharp-regex-redos-taint-hint
    }
}
