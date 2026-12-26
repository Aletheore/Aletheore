func handleRequest(w http.ResponseWriter, r *http.Request) {
    response, err := http.Get(url) // ruleid: go-request-handler-outbound-call-no-timeout
    _ = response
    _ = err
}
