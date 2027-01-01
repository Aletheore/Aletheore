class Handler {
    bool Handle() {
        var value = Request.Query["value"];
        return Regex.IsMatch(value, "^[a-z0-9]+$"); // ok: csharp-regex-redos-taint-hint
    }
}
