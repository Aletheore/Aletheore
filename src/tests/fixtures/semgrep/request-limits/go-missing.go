// ruleid: request-size-limit-not-obvious
func main() {
	srv := &http.Server{Addr: ":8080"}
	_ = srv
	upload := func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.ReadAll(r.Body)
	}
	_ = upload
}
