package handlers

import (
	"net/http"

	"example.com/widgets/template"
)

// A package named template that is not html/template.
func otherPackage(w http.ResponseWriter, r *http.Request) {
	// ok: go-template-html-request
	_ = template.HTML(r.FormValue("bio"))
	// ok: go-template-html-request
	_ = template.JS(r.FormValue("cb"))
}
