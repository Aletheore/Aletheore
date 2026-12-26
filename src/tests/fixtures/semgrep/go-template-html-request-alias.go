package handlers

import (
	"html"
	htmpl "html/template"
	"net/http"
)

// html/template under another name.
func aliased(w http.ResponseWriter, r *http.Request) {
	// ruleid: go-template-html-request
	_ = htmpl.HTML(r.FormValue("bio"))
	// ruleid: go-template-html-request
	_ = htmpl.JS(r.URL.Query().Get("cb"))
	// ruleid: go-template-html-request
	_ = htmpl.HTMLAttr(r.Header.Get("X-Attr"))
	// ok: go-template-html-request
	_ = htmpl.HTML(html.EscapeString(r.FormValue("bio")))
}
