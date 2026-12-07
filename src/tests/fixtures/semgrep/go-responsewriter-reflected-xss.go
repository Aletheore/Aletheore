package handlers

import (
	"encoding/json"
	"fmt"
	"html"
	"html/template"
	"io"
	"log"
	"net/http"
	"net/url"
	"os"
	"strconv"

	"github.com/go-chi/chi/v5"
	"github.com/gorilla/mux"
)

// The three forms from the issue.
func greet(w http.ResponseWriter, r *http.Request) {
	name := r.FormValue("name")
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprintf(w, "<h1>Hello %s</h1>", name)
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.URL.Query().Get("q"))
	// ruleid: go-responsewriter-reflected-xss
	w.Write([]byte(r.FormValue("x")))
}

func otherSinks(w http.ResponseWriter, r *http.Request) {
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprintln(w, r.PostFormValue("comment"))
	// ruleid: go-responsewriter-reflected-xss
	io.WriteString(w, r.Header.Get("X-Forwarded-Host"))
}

func otherSources(w http.ResponseWriter, r *http.Request) {
	query := r.URL.Query()
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, query.Get("q"))
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.URL.Query()["tag"][0])
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.PathValue("id"))
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, mux.Vars(r)["id"])
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, chi.URLParam(r, "id"))
}

// Through a local variable and a string built from it.
func throughVariables(w http.ResponseWriter, r *http.Request) {
	name := r.FormValue("name")
	page := "<p>" + name + "</p>"
	// ruleid: go-responsewriter-reflected-xss
	io.WriteString(w, page)
	body := fmt.Sprintf("<p>%s</p>", name)
	// ruleid: go-responsewriter-reflected-xss
	w.Write([]byte(body))
}

// Two request values in one call are one finding.
func twoValuesOneCall(w http.ResponseWriter, r *http.Request) {
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprintf(w, "<p>%s %s</p>", r.FormValue("first"), r.FormValue("last"))
}

// A markup Content-Type does not make the write safe.
func htmlContentType(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprintf(w, "<h1>Hello %s</h1>", r.FormValue("name"))
}

func svgContentType(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "image/svg+xml")
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprintf(w, "<svg><text>%s</text></svg>", r.FormValue("label"))
}

// A Content-Type the rule cannot read stays reported.
func variableContentType(w http.ResponseWriter, r *http.Request, contentType string) {
	w.Header().Set("Content-Type", contentType)
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

// Set after the write, the header is too late.
func contentTypeAfterWrite(w http.ResponseWriter, r *http.Request) {
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
	w.Header().Set("Content-Type", "text/plain")
}

// The last Content-Type set is the one sent.
func contentTypeSetAgain(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/plain")
	w.Header().Set("Content-Type", "text/html")
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

func contentTypeSetAgainInBranch(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	if r.URL.Query().Get("format") == "html" {
		w.Header().Set("Content-Type", "text/html")
	}
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

func contentTypeSetAgainFromVariable(w http.ResponseWriter, r *http.Request, contentType string) {
	w.Header().Set("Content-Type", "text/plain")
	w.Header().Set("Content-Type", contentType)
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

func contentTypeSetAgainInElse(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/plain")
	if r.Method == "POST" {
		w.Header().Set("Cache-Control", "no-store")
	} else {
		w.Header().Set("Content-Type", "text/html")
	}
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

func contentTypeSetAgainInSwitch(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/plain")
	switch r.Method {
	case "POST":
		w.Header().Set("Content-Type", "text/html")
	}
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

func contentTypeSetAgainInLoop(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/plain")
	for _, accepted := range r.Header["Accept"] {
		if accepted == "text/html" {
			w.Header().Set("Content-Type", "text/html")
		}
	}
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

// A type built from parts is one the rule cannot read.
func contentTypeSetAgainFromParts(w http.ResponseWriter, r *http.Request, subtype string) {
	w.Header().Set("Content-Type", "text/plain")
	w.Header().Set("Content-Type", "text/"+subtype)
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

// Once the response has started, a header changes nothing.
func contentTypeAfterFirstWrite(w http.ResponseWriter, r *http.Request) {
	fmt.Fprint(w, "<h1>Results</h1>")
	w.Header().Set("Content-Type", "text/plain")
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

func contentTypeAfterWriteHeader(w http.ResponseWriter, r *http.Request) {
	w.WriteHeader(http.StatusOK)
	w.Header().Set("Content-Type", "text/plain")
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

// The maps behind FormValue and PostFormValue.
func formMaps(w http.ResponseWriter, r *http.Request) {
	r.ParseForm()
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.Form.Get("name"))
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.PostForm.Get("name"))
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.Form["name"][0])
}

// Another header says nothing about the body.
func unrelatedHeader(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

// Set in one branch only, the header may not be there.
func contentTypeInOneBranch(w http.ResponseWriter, r *http.Request) {
	if r.Method == http.MethodPost {
		w.Header().Set("Content-Type", "text/plain")
	}
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

// The header of another writer.
func contentTypeOfAnotherWriter(w http.ResponseWriter, other http.ResponseWriter, r *http.Request) {
	other.Header().Set("Content-Type", "text/plain")
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

type server struct{}

func (s *server) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	// ruleid: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

func routes() {
	http.HandleFunc("/hello", func(w http.ResponseWriter, r *http.Request) {
		// ruleid: go-responsewriter-reflected-xss
		fmt.Fprint(w, r.FormValue("name"))
	})
}

func escaped(w http.ResponseWriter, r *http.Request) {
	name := html.EscapeString(r.FormValue("name"))
	// ok: go-responsewriter-reflected-xss
	fmt.Fprintf(w, "<h1>Hello %s</h1>", name)
	// ok: go-responsewriter-reflected-xss
	fmt.Fprintf(w, "<p>%s</p>", template.HTMLEscapeString(r.FormValue("bio")))
	// ok: go-responsewriter-reflected-xss
	fmt.Fprintf(w, "<a href=\"/search?q=%s\">again</a>", url.QueryEscape(r.URL.Query().Get("q")))
}

func constantString(w http.ResponseWriter, r *http.Request) {
	// ok: go-responsewriter-reflected-xss
	fmt.Fprint(w, "<h1>Hello</h1>")
	// ok: go-responsewriter-reflected-xss
	w.Write([]byte("ok"))
}

func jsonEncoder(w http.ResponseWriter, r *http.Request) {
	// ok: go-responsewriter-reflected-xss
	json.NewEncoder(w).Encode(map[string]string{"name": r.FormValue("name")})
}

func plainText(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	// ok: go-responsewriter-reflected-xss
	fmt.Fprintf(w, "Hello %s", r.FormValue("name"))
}

func jsonByHand(w http.ResponseWriter, r *http.Request) {
	w.Header().Add("content-type", "application/json")
	w.WriteHeader(http.StatusOK)
	// ok: go-responsewriter-reflected-xss
	fmt.Fprintf(w, "{\"name\": %q}", r.FormValue("name"))
}

// The header set before a branch covers the writes inside it.
func plainTextThenBranch(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/csv")
	if r.Method == http.MethodPost {
		// ok: go-responsewriter-reflected-xss
		fmt.Fprintln(w, r.FormValue("name"))
	}
}

// Markup first, then a type that is not markup: the last one set is sent.
func markupThenPlainText(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/html")
	w.Header().Set("Content-Type", "text/plain")
	// ok: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

// Other headers, the status line and earlier writes after the type is set.
func plainTextThenMore(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/plain")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(http.StatusOK)
	fmt.Fprint(w, "name: ")
	// ok: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

// Set again to another type that is not markup.
func plainTextThenCsv(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/plain")
	if r.URL.Query().Get("format") == "csv" {
		w.Header().Set("Content-Type", "text/csv")
	}
	// ok: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

// A write in a branch that returns has not started this response.
func earlyReturnsThenPlainText(w http.ResponseWriter, r *http.Request) {
	if r.Method != "GET" {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	if r.URL.Query().Get("dry") != "" {
		fmt.Fprint(w, "nothing to do")
		return
	}
	w.Header().Set("Content-Type", "text/plain")
	// ok: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

// Printing the writer is not a write to it.
func printedWriterThenPlainText(w http.ResponseWriter, r *http.Request) {
	fmt.Println(w)
	w.Header().Set("Content-Type", "text/plain")
	// ok: go-responsewriter-reflected-xss
	fmt.Fprint(w, r.FormValue("name"))
}

func length(w http.ResponseWriter, r *http.Request) {
	// ok: go-responsewriter-reflected-xss
	fmt.Fprintf(w, "<p>%d characters</p>", len(r.FormValue("name")))
}

func number(w http.ResponseWriter, r *http.Request) {
	page, err := strconv.Atoi(r.FormValue("page"))
	if err != nil {
		http.Error(w, "bad page", http.StatusBadRequest)
		return
	}
	// ok: go-responsewriter-reflected-xss
	fmt.Fprintf(w, "<p>Page %d</p>", page)
}

// http.Error sends text/plain with nosniff.
func errorResponse(w http.ResponseWriter, r *http.Request) {
	// ok: go-responsewriter-reflected-xss
	http.Error(w, "unknown user "+r.FormValue("name"), http.StatusNotFound)
}

var page = template.Must(template.New("page").Parse("<h1>Hello {{.}}</h1>"))

// html/template escapes for the place the value lands in.
func htmlTemplate(w http.ResponseWriter, r *http.Request) {
	// ok: go-responsewriter-reflected-xss
	page.Execute(w, r.FormValue("name"))
}

// Writers that are not the response.
func otherWriters(w http.ResponseWriter, r *http.Request) {
	name := r.FormValue("name")
	// ok: go-responsewriter-reflected-xss
	fmt.Fprintf(os.Stderr, "greeting %s\n", name)
	// ok: go-responsewriter-reflected-xss
	log.Printf("greeting %s", name)
	fmt.Fprint(w, "done")
}

// Data that did not come from the request.
func notRequestData(w http.ResponseWriter, r *http.Request) {
	host, _ := os.Hostname()
	// ok: go-responsewriter-reflected-xss
	fmt.Fprintf(w, "<p>served by %s</p>", host)
}
