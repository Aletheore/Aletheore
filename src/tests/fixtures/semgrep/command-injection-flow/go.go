exec.Command("sh", "-c", r.URL.Query().Get("command")).Run() // ruleid: command-injection-go-hint
exec.Command("git", "status", r.URL.Query().Get("path")).Run() // ok: command-injection-go-hint
