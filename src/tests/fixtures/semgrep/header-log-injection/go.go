// ruleid-next-line: header-log-injection-go-hint
w.Header().Set("X-Name", r.URL.Query().Get("name"))
// ok: header-log-injection-go-hint
w.Header().Set("X-Name", "safe")
