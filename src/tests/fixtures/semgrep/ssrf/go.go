// ruleid-next-line: ssrf-go-hint
http.Get(r.URL.Query().Get("url"))
// ruleid-next-line: ssrf-go-hint
http.Get(c.Query("target"))
// ok: ssrf-go-hint
http.Get("https://api.example.test/status")
