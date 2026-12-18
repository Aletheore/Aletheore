// ruleid-next-line: ssrf-go-hint
http.Get(r.URL.Query().Get("url"))
// ok: ssrf-go-hint
http.Get("https://api.example.test/status")
