package handlers

import (
	"fmt"
	"html"
	"html/template"
	"net/http"
	"net/url"
	"os"
	"strconv"

	"github.com/go-chi/chi/v5"
	"github.com/gorilla/mux"
	"github.com/microcosm-cc/bluemonday"
)

var page = template.Must(template.New("page").Parse("<div>{{.Bio}}</div><script>{{.Callback}}</script>"))

// The three conversions from the issue.
func profile(w http.ResponseWriter, r *http.Request) {
	// ruleid: go-template-html-request
	bio := template.HTML(r.FormValue("bio"))
	// ruleid: go-template-html-request
	callback := template.JS(r.URL.Query().Get("cb"))
	// ruleid: go-template-html-request
	attr := template.HTMLAttr(r.Header.Get("X-Attr"))
	page.Execute(w, map[string]any{"Bio": bio, "Callback": callback, "Attr": attr})
}

func otherSources(w http.ResponseWriter, r *http.Request) {
	r.ParseForm()
	query := r.URL.Query()
	// ruleid: go-template-html-request
	_ = template.HTML(r.PostFormValue("comment"))
	// ruleid: go-template-html-request
	_ = template.HTML(r.Form["name"][0])
	// ruleid: go-template-html-request
	_ = template.HTML(r.PostForm.Get("name"))
	// ruleid: go-template-html-request
	_ = template.HTML(query.Get("q"))
	// ruleid: go-template-html-request
	_ = template.HTML(r.PathValue("id"))
	// ruleid: go-template-html-request
	_ = template.HTML(mux.Vars(r)["id"])
	// ruleid: go-template-html-request
	_ = template.HTML(chi.URLParam(r, "id"))
}

// Through a local variable and a string built from it.
func throughVariables(w http.ResponseWriter, r *http.Request) {
	name := r.FormValue("name")
	markup := "<p>" + name + "</p>"
	// ruleid: go-template-html-request
	page.Execute(w, map[string]any{"Bio": template.HTML(markup)})
	// ruleid: go-template-html-request
	page.Execute(w, template.HTML(fmt.Sprintf("<p>%s</p>", name)))
}

type view struct {
	Bio template.HTML
}

func structField(w http.ResponseWriter, r *http.Request) {
	// ruleid: go-template-html-request
	v := view{Bio: template.HTML(r.FormValue("bio"))}
	page.Execute(w, v)
}

// HTML escaping does not make a value safe to run as script.
func htmlEscapedIntoScript(w http.ResponseWriter, r *http.Request) {
	escaped := html.EscapeString(r.FormValue("cb"))
	// ruleid: go-template-html-request
	page.Execute(w, map[string]any{"Callback": template.JS(escaped)})
}

// An escaper's output as the whole value: an HTMLAttr is a whole attribute, so
// `onmouseover=alert(1)` passes through HTML escaping, and a JS value outside
// quotes is code, which JavaScript escaping leaves intact.
func escapedButUnquoted(w http.ResponseWriter, r *http.Request) {
	// ruleid: go-template-html-request
	_ = template.HTMLAttr(html.EscapeString(r.FormValue("attr")))
	// ruleid: go-template-html-request
	_ = template.HTMLAttr(template.HTMLEscapeString(r.FormValue("attr")))
	p := bluemonday.UGCPolicy()
	// ruleid: go-template-html-request
	_ = template.HTMLAttr(p.Sanitize(r.FormValue("attr")))
	// ruleid: go-template-html-request
	_ = template.JS(template.JSEscapeString(r.FormValue("cb")))
	// ruleid: go-template-html-request
	_ = template.JS(template.JSEscaper(r.FormValue("cb")))
}

// Path escaping keeps = and &, so `location=name` survives it.
func pathEscapedIntoScript(w http.ResponseWriter, r *http.Request) {
	// ruleid: go-template-html-request
	_ = template.JS(url.PathEscape(r.FormValue("next")))
	// ruleid: go-template-html-request
	_ = template.HTMLAttr(url.PathEscape(r.FormValue("attr")))
}

func routes() {
	http.HandleFunc("/hello", func(w http.ResponseWriter, r *http.Request) {
		// ruleid: go-template-html-request
		page.Execute(w, template.HTML(r.FormValue("name")))
	})
}

func constants(w http.ResponseWriter, r *http.Request) {
	// ok: go-template-html-request
	_ = template.HTML("<b>hello</b>")
	// ok: go-template-html-request
	_ = template.JS("console.log(1)")
	// ok: go-template-html-request
	_ = template.HTMLAttr(`title="hello"`)
}

func escaped(w http.ResponseWriter, r *http.Request) {
	// ok: go-template-html-request
	_ = template.HTML(html.EscapeString(r.FormValue("bio")))
	name := html.EscapeString(r.FormValue("name"))
	// ok: go-template-html-request
	_ = template.HTML("<b>" + name + "</b>")
	// ok: go-template-html-request
	_ = template.HTML(template.HTMLEscapeString(r.FormValue("bio")))
	// ok: go-template-html-request
	_ = template.HTML(template.HTMLEscaper(r.FormValue("bio")))
	// ok: go-template-html-request
	_ = template.HTMLAttr(`title="` + html.EscapeString(r.FormValue("title")) + `"`)
	// ok: go-template-html-request
	_ = template.JS("var name = '" + template.JSEscapeString(r.FormValue("name")) + "';")
	// ok: go-template-html-request
	_ = template.JS("var name = '" + template.JSEscaper(r.FormValue("name")) + "';")
}

// JavaScript escaping also escapes < > & ' " and =, so its output cannot open
// a tag or an attribute.
func jsEscapedIntoMarkup(w http.ResponseWriter, r *http.Request) {
	// ok: go-template-html-request
	_ = template.HTML(template.JSEscapeString(r.FormValue("bio")))
	// ok: go-template-html-request
	_ = template.HTMLAttr(template.JSEscapeString(r.FormValue("attr")))
	// ok: go-template-html-request
	_ = template.HTML("<p>" + template.JSEscaper(r.FormValue("bio")) + "</p>")
}

func percentEncoded(w http.ResponseWriter, r *http.Request) {
	// ok: go-template-html-request
	_ = template.HTMLAttr(`href="/search?q=` + url.QueryEscape(r.FormValue("q")) + `"`)
	// ok: go-template-html-request
	_ = template.HTML(`<a href="/u/` + url.PathEscape(r.PathValue("user")) + `">me</a>`)
}

func bluemondayPolicy(w http.ResponseWriter, r *http.Request) {
	p := bluemonday.UGCPolicy()
	// ok: go-template-html-request
	_ = template.HTML(p.Sanitize(r.FormValue("bio")))
	// ok: go-template-html-request
	_ = template.HTML(p.SanitizeBytes([]byte(r.FormValue("bio"))))
}

func numbers(w http.ResponseWriter, r *http.Request) {
	count, _ := strconv.Atoi(r.FormValue("count"))
	// ok: go-template-html-request
	_ = template.JS(fmt.Sprintf("var count = %d;", count))
	price, _ := strconv.ParseFloat(r.FormValue("price"), 64)
	// ok: go-template-html-request
	_ = template.HTML(fmt.Sprintf("<b>%.2f</b>", price))
	id, _ := strconv.ParseInt(r.FormValue("id"), 10, 64)
	// ok: go-template-html-request
	_ = template.JS(fmt.Sprintf("var id = %d;", id))
	pageNum, _ := strconv.ParseUint(r.FormValue("page"), 10, 32)
	// ok: go-template-html-request
	_ = template.HTML(fmt.Sprintf("<p>page %d</p>", pageNum))
	debug, _ := strconv.ParseBool(r.FormValue("debug"))
	// ok: go-template-html-request
	_ = template.JS(fmt.Sprintf("var debug = %t;", debug))
	// ok: go-template-html-request
	_ = template.HTML(fmt.Sprintf("<p>%d characters</p>", len(r.FormValue("name"))))
}

// A plain string is escaped by html/template.
func plainString(w http.ResponseWriter, r *http.Request) {
	// ok: go-template-html-request
	page.Execute(w, map[string]any{"Bio": r.FormValue("bio")})
}

// Data that did not come from the request.
func notRequestData(w http.ResponseWriter, r *http.Request, trusted string) {
	host, _ := os.Hostname()
	// ok: go-template-html-request
	_ = template.HTML("<p>served by " + host + "</p>")
	// ok: go-template-html-request
	_ = template.HTML(trusted)
}

type widget struct{}

func (widget) HTML(s string) string { return s }

// A method called HTML on another type.
func otherHTMLMethod(w http.ResponseWriter, r *http.Request) {
	var wd widget
	// ok: go-template-html-request
	_ = wd.HTML(r.FormValue("bio"))
}
