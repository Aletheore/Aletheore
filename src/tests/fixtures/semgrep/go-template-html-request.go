package handlers

import (
	"fmt"
	"html"
	"html/template"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"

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
// a tag. It does not clear template.HTMLAttr (see jsEscapedIntoAttribute).
func jsEscapedIntoMarkup(w http.ResponseWriter, r *http.Request) {
	// ok: go-template-html-request
	_ = template.HTML(template.JSEscapeString(r.FormValue("bio")))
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

// A value escaped into a variable is reported the same as the inline form.
func escapedThroughVariable(w http.ResponseWriter, r *http.Request) {
	s := html.EscapeString(r.FormValue("x"))
	// ruleid: go-template-html-request
	_ = template.HTMLAttr(s)
	j := template.JSEscapeString(r.FormValue("x"))
	// ruleid: go-template-html-request
	_ = template.JS(j)
	p := bluemonday.UGCPolicy()
	clean := p.Sanitize(r.FormValue("x"))
	// ruleid: go-template-html-request
	_ = template.HTMLAttr(clean)
	pe := url.PathEscape(r.FormValue("x"))
	// ruleid: go-template-html-request
	_ = template.HTMLAttr(pe)
	// ruleid: go-template-html-request
	_ = template.HTMLAttr(strings.TrimSpace(s))
	// The escaped value placed inside a quoted attribute or string stays safe.
	attr := `title="` + s + `"`
	// ok: go-template-html-request
	_ = template.HTMLAttr(attr)
	code := "var n = '" + j + "';"
	// ok: go-template-html-request
	_ = template.JS(code)
	// ok: go-template-html-request
	_ = template.HTMLAttr(fmt.Sprintf("title=%q", s))
	// ok: go-template-html-request
	_ = template.HTMLAttr(fmt.Sprint(`title="`, s, `"`))
	// ok: go-template-html-request
	_ = template.JS(strings.Join([]string{"var n = '", j, "';"}, ""))
	built := `title="`
	built += s
	built += `"`
	// ok: go-template-html-request
	_ = template.HTMLAttr(built)
	// ok: go-template-html-request
	_ = template.HTML(s)
	// ok: go-template-html-request
	_ = template.HTML(strings.TrimSpace(s))
	n, _ := strconv.Atoi(r.FormValue("n"))
	// ok: go-template-html-request
	_ = template.HTMLAttr(fmt.Sprintf("data-n=%d", n))
}

// JS escaping turns " into \", which does not stop an HTML parser ending the
// attribute at the quote, so it does not clear template.HTMLAttr.
func jsEscapedIntoAttribute(w http.ResponseWriter, r *http.Request) {
	// ruleid: go-template-html-request
	_ = template.HTMLAttr(template.JSEscapeString(r.FormValue("x")))
	// ruleid: go-template-html-request
	_ = template.HTMLAttr(template.JSEscaper(r.FormValue("x")))
	// ruleid: go-template-html-request
	_ = template.HTMLAttr(`title="` + template.JSEscapeString(r.FormValue("x")) + `"`)
	j := template.JSEscapeString(r.FormValue("x"))
	// ruleid: go-template-html-request
	_ = template.HTMLAttr(j)
	// ok: go-template-html-request
	_ = template.HTML(j)
}

// More request data: the URL, the request line, header maps and cookies.
func moreRequestSources(w http.ResponseWriter, r *http.Request) {
	// ruleid: go-template-html-request
	_ = template.HTML(r.URL.Path)
	// ruleid: go-template-html-request
	_ = template.HTML(r.URL.RawQuery)
	// ruleid: go-template-html-request
	_ = template.HTML(r.RequestURI)
	// ruleid: go-template-html-request
	_ = template.HTML(r.Header["X-Name"][0])
	// ruleid: go-template-html-request
	_ = template.HTML(r.Header.Values("X-Name")[0])
	c, err := r.Cookie("session")
	// ruleid: go-template-html-request
	_ = template.HTML(c.Value)
	// The error is not request data.
	// ok: go-template-html-request
	_ = template.HTML(err.Error())
	if d, err := r.Cookie("theme"); err == nil {
		// ruleid: go-template-html-request
		_ = template.HTML(d.Value)
	}
	var e *http.Cookie
	e, _ = r.Cookie("lang")
	// ruleid: go-template-html-request
	_ = template.HTML(e.Value)
	// ok: go-template-html-request
	_ = template.HTML(html.EscapeString(r.URL.Path))
}

// template.URL skips the scheme filter, so request data can send a
// `javascript:` URL to an href. Escaping does not remove the scheme.
func urlConversions(w http.ResponseWriter, r *http.Request) {
	// ruleid: go-template-html-request
	_ = template.URL(r.FormValue("next"))
	next := r.URL.Query().Get("next")
	// ruleid: go-template-html-request
	_ = template.URL(next)
	// ruleid: go-template-html-request
	_ = template.URL(html.EscapeString(r.FormValue("next")))
	// ruleid: go-template-html-request
	_ = template.URL(url.PathEscape(r.FormValue("next")))
	// ruleid: go-template-html-request
	_ = template.URL(template.JSEscapeString(r.FormValue("next")))
	// ruleid: go-template-html-request
	_ = template.URL(r.PathValue("to") + "/home")
	// ruleid: go-template-html-request
	_ = template.URL(fmt.Sprintf("%s/home", r.FormValue("to")))
	// ruleid: go-template-html-request
	_ = template.URL(strings.TrimSpace(next))
	// A prefix put into a variable first is not followed.
	built := "/search?q=" + next
	// ruleid: go-template-html-request
	_ = template.URL(built)
	// A literal that is not a URL start does not fix the scheme.
	// ruleid: go-template-html-request
	_ = template.URL("" + next)
	// ruleid: go-template-html-request
	_ = template.URL("javascript" + next)
	// ruleid: go-template-html-request
	_ = template.URL("//" + next)
	// ruleid: go-template-html-request
	page.Execute(w, map[string]any{"Next": template.URL(r.FormValue("next"))})
}

func urlSafe(w http.ResponseWriter, r *http.Request) {
	next := r.FormValue("next")
	// ok: go-template-html-request
	_ = template.URL("/home")
	// ok: go-template-html-request
	_ = template.URL("https://example.com/")
	// ok: go-template-html-request
	_ = template.URL(url.QueryEscape(next))
	// The scheme is fixed by the literal in front.
	// ok: go-template-html-request
	_ = template.URL("/search?q=" + next)
	// ok: go-template-html-request
	_ = template.URL("/search?q=" + url.QueryEscape(next) + "&page=2")
	// ok: go-template-html-request
	_ = template.URL("/users/" + r.PathValue("id") + "/profile")
	// ok: go-template-html-request
	_ = template.URL("?page=" + next)
	// ok: go-template-html-request
	_ = template.URL("#" + next)
	// ok: go-template-html-request
	_ = template.URL("https://example.com/search?q=" + next)
	// ok: go-template-html-request
	_ = template.URL(fmt.Sprintf("/search?q=%s", next))
	// ok: go-template-html-request
	_ = template.URL(fmt.Sprintf("https://example.com/u/%s", r.PathValue("id")))
	count, _ := strconv.Atoi(r.FormValue("page"))
	// ok: go-template-html-request
	_ = template.URL(fmt.Sprintf("%d", count))
	host, _ := os.Hostname()
	// ok: go-template-html-request
	_ = template.URL(host)
}
