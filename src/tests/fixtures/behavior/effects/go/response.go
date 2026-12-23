package a

import "net/http"
func f(w http.ResponseWriter, r *http.Request, bag Bag) {
	http.SetCookie(w, &http.Cookie{Name: "sid", Secure: true})  // effect: cookie sid
	w.Header().Set("X-A", "1")  // effect: header X-A
	w.WriteHeader(http.StatusNotFound)  // effect: status 404
	bag.WriteHeader(404)  // not an effect
}
