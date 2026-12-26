// ruleid-next-line: request-handler-direct-sync-external-call
func handleRequest(w http.ResponseWriter, r *http.Request) { http.Get(url) }
