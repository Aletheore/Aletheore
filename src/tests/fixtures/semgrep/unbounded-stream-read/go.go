package demo
import (
  "io"
  "net/http"
)
func read(r *Request) []byte {
  body, _ := io.ReadAll(r.Body) // ruleid: unbounded-request-stream-read
  bounded, _ := io.ReadAll(io.LimitReader(r.Body, 1024)) // ok: unbounded-request-stream-read
  maxBytes := http.MaxBytesReader(w, r.Body, 1024)
  capped, _ := io.ReadAll(maxBytes) // ok: unbounded-request-stream-read
  return body
}
