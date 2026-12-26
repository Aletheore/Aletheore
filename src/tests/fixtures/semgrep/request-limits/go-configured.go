srv := &http.Server{Addr: ":8080"}
func h(w http.ResponseWriter, r *http.Request) { r.Body = http.MaxBytesReader(w, r.Body, 1<<20) } // ok: request-size-limit-not-obvious
