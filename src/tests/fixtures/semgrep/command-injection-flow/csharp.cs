Process.Start("cmd.exe", "/c " + Request.Query["command"]); // ruleid: command-injection-csharp-hint
Process.Start("git", "status " + Request.Query["path"]); // ok: command-injection-csharp-hint
