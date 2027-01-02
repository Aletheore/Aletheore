package handlers

import "github.com/antchfx/htmlquery"

func handler(doc *html.Node, name string) {
	htmlquery.Query(doc, "//user[@name='admin']") // ok: go-xpath-injection
}
