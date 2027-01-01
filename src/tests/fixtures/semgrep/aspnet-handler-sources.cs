using Microsoft.AspNetCore.Mvc;

class BoundInputController
{
    void UnsafeSql([FromQuery] string name)
    {
        // ruleid-next-line: sql-injection-csharp-hint
        db.FromSqlRaw("SELECT * FROM accounts WHERE name = '" + name + "'");
    }

    void UnsafeShell([FromHeader] string command)
    {
        // ruleid-next-line: command-injection-csharp-hint
        Process.Start("cmd.exe", "/c " + command);
    }

    void UnsafeUrl([FromRoute] string target)
    {
        // ruleid-next-line: ssrf-csharp-hint
        client.GetAsync(target);
    }

    void UnsafePath([FromForm] string filename)
    {
        // ruleid-next-line: path-traversal-csharp-hint
        File.ReadAllText(filename);
    }

    string UnsafeHtml([FromQuery] string name)
    {
        // ruleid-next-line: csharp-xss-taint
        return Html.Raw(name);
    }

    string SafeHelper(string value)
    {
        // ok: command-injection-csharp-hint
        Process.Start("cmd.exe", "/c " + value);
        // ok: ssrf-csharp-hint
        client.GetAsync(value);
        // ok: path-traversal-csharp-hint
        File.ReadAllText(value);
        // ok: sql-injection-csharp-hint
        db.FromSqlRaw("SELECT * FROM accounts WHERE name = '" + value + "'");
        // ok: csharp-xss-taint
        return Html.Raw(value);
    }
}
