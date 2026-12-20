exec.Command("sh", "-c", r.URL.Query().Get("command")).Run() // ruleid: command-injection-go-hint
exec.Command("git", "status", r.URL.Query().Get("path")).Run() // ok: command-injection-go-hint
exec.CommandContext(ctx, "sh", "-c", r.FormValue("command")).Run() // ruleid: command-injection-go-hint
exec.CommandContext(ctx, "git", "status", r.FormValue("path")).Run() // ok: command-injection-go-hint
exec.Command("bash", "-c", os.Getenv("COMMAND")).Run() // ruleid: command-injection-go-hint
func ginCommand(c *gin.Context) {
    exec.Command("sh", "-c", c.PostForm("command")).Run() // ruleid: command-injection-go-hint
}

func ginBodyCommand(c *gin.Context) {
    var body struct{ Command string }
    _ = c.ShouldBindJSON(&body)
    exec.Command("sh", "-c", body.Command).Run() // ruleid: command-injection-go-hint
}
exec.Command("git", "status", os.Getenv("PATH")).Run() // ok: command-injection-go-hint
