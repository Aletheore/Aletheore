Process.Start("cmd.exe", "/c " + Request.Query["command"]); // ruleid: command-injection-csharp-hint
Process.Start("git", "status " + Request.Query["path"]); // ok: command-injection-csharp-hint
Process.Start("cmd.exe", "/c " + Environment.GetEnvironmentVariable("COMMAND")); // ruleid: command-injection-csharp-hint
Process.Start("cmd.exe", "/c " + System.Environment.GetEnvironmentVariable("COMMAND")); // ruleid: command-injection-csharp-hint
Process.Start("git", "status " + Environment.GetEnvironmentVariable("PATH")); // ok: command-injection-csharp-hint
