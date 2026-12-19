// ruleid-next-line: ssrf-go-hint
http.Get(r.URL.Query().Get("url"))
// ruleid-next-line: ssrf-go-hint
http.Get(c.Query("target"))
// ok: ssrf-go-hint
http.Get("https://api.example.test/status")
// ruleid-next-line: ssrf-go-hint
http.NewRequestWithContext(ctx, "GET", r.FormValue("url"), nil)
client.Get(c.Query("target")) // ruleid: ssrf-go-hint
// ok: ssrf-go-hint
http.NewRequestWithContext(ctx, "GET", "https://api.example.test/status", nil)
client.Get("https://api.example.test/status") // ok: ssrf-go-hint
