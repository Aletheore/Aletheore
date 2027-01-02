func handleRequest(w http.ResponseWriter, r *http.Request) { client := http.Client{Timeout: 5}; client.Do(req) }
