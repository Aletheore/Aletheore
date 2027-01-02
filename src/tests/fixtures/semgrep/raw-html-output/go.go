func render(w http.ResponseWriter, r *http.Request) {
	userInput := r.URL.Query().Get("name")
	fmt.Fprint(w, template.HTML(userInput)) // ruleid: raw-html-output; ruleid: go-xss-taint
	fmt.Fprint(w, template.HTML(template.HTMLEscapeString(userInput))) // ok: go-xss-taint; ok: raw-html-output
}
