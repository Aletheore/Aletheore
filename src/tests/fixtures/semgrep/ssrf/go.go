// ruleid-next-line: ssrf-go-hint
http.Get(r.URL.Query().Get("url"))

func ginOutbound(c *gin.Context) {
// ruleid-next-line: ssrf-go-hint
http.Get(c.Query("target"))
// ok: ssrf-go-hint
http.Get("https://api.example.test/status")
// URL request construction alone does not perform network I/O.
http.NewRequestWithContext(ctx, "GET", r.FormValue("url"), nil)
parsedTarget, _ := url.Parse(r.FormValue("url"))
parsedRequest, _ := http.NewRequestWithContext(ctx, "GET", parsedTarget.String(), nil)
// ruleid-next-line: ssrf-go-hint
client.Do(parsedRequest)
outboundRequest, _ := http.NewRequestWithContext(ctx, "GET", r.FormValue("url"), nil)
// ruleid-next-line: ssrf-go-hint
client.Do(outboundRequest)
client.Get(c.Query("target")) // ruleid: ssrf-go-hint
// ruleid-next-line: ssrf-go-hint
client.Get(c.DefaultQuery("target", "https://fallback.example.test"))
// ok: ssrf-go-hint
http.NewRequestWithContext(ctx, "GET", "https://api.example.test/status", nil)
client.Get("https://api.example.test/status") // ok: ssrf-go-hint
}

func ginBodyOutbound(c *gin.Context) {
    var body struct{ Target string }
    _ = c.ShouldBindJSON(&body)
    // ruleid-next-line: ssrf-go-hint
    client.Get(body.Target)
}
