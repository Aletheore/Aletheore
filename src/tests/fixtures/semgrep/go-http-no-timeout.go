package example

import "net/http"

func unbounded(url string) {
	_, _ = http.Get(url) // ruleid: go-http-no-timeout
}

func bounded(client *http.Client, request *http.Request) {
	_, _ = client.Do(request) // ok: go-http-no-timeout
}
