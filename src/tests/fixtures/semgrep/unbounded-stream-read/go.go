package demo
import "io"
func read(r *Request) []byte {
  body, _ := io.ReadAll(r.Body) // ruleid: unbounded-request-stream-read
  return body
}
