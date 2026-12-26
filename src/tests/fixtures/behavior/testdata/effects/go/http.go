package a

import "net/http"
func f(q Queue) {
	http.Post("https://x.io/pay", "text/plain", nil)  // effect: POST /pay
	q.Post("x", "y", nil)  // not an effect
}
