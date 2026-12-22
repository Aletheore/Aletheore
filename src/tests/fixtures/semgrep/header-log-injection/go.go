// ruleid-next-line: header-log-injection-go-hint
w.Header().Set("X-Name", r.URL.Query().Get("name"))
// ok: header-log-injection-go-hint
w.Header().Set("X-Name", "safe")

func nonLogFormatting(r *http.Request) {
    value := r.URL.Query().Get("name")
    _ = fmt.Sprintf("name=%s", value) // ok: header-log-injection-go-hint
    _ = strings.Contains(value, "x") // ok: header-log-injection-go-hint
}

func requestValueLogged(r *http.Request) {
    // ruleid-next-line: header-log-injection-go-hint
    log.Printf("name=%s", r.URL.Query().Get("name"))
}

func structuredRequestValueLogged(r *http.Request, logger *slog.Logger) {
    // ruleid-next-line: header-log-injection-go-hint
    logger.Error("request name", "name", r.URL.Query().Get("name"))
}

func formattedRequestValueLogged(r *http.Request, logger *logrus.Logger) {
    // ruleid-next-line: header-log-injection-go-hint
    logger.Errorf("request name=%s", r.URL.Query().Get("name"))
}
