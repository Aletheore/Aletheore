package handlers

import (
	"net/http"
	"github.com/antchfx/htmlquery"
)

func handler(w http.ResponseWriter, r *http.Request, doc *html.Node) {
	expression := "//user[@name='" + r.URL.Query().Get("name") + "']"
	htmlquery.Query(doc, expression) // ruleid: go-xpath-injection
}
